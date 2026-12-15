"""Independent steady 400 kHz SCL witness at a fitted target port.

No peer is assumed to be fitted. This checks the admissible waveform set of an
external source against the measured-in-software assembly and threshold model.
"""

from argparse import ArgumentParser
from itertools import product
import json
from math import ceil, exp, log, log1p
from pathlib import Path
from clock_feedback_053 import catalogs, inspect, need, one, packet


def envelope(
    bus, period=2500.0, drive=(0.003, 0.005), pull_down=(60.0, 75.0), duty=None
):
    # mA values converted to A; nF times ohm = ns.
    c = bus["bus_pf"] * 0.001
    lo, hi = 3.201, 3.399
    shift = bus["shifted_references"]["bound_per_node_v"]
    leak = bus["total_leakage_ua"] * 1e-6
    r0 = bus["pull_ohm"] * 0.99 * 0.9945
    r1 = bus["pull_ohm"] * 1.01 * 1.0055 + max(bus["wire_ohm"])
    v0, v1 = lo - leak * r1, hi + leak * r1
    a, b = 0.3 * lo - shift, 0.7 * hi + shift
    m, M = drive
    z, Z = pull_down
    need(
        0 < m <= M and 0 < z <= Z and 0 < r0 <= r1 and 0 < c and period > 0,
        "positive inputs",
    )
    need(0 <= shift and 0 <= leak and a < b < v0, "receiver levels")
    minimum = -shift + z * (v0 + shift) / (r1 + z)
    maximum = shift + Z * (v1 - shift) / (r0 + Z)
    knee0, knee1 = -shift + m * z, shift + M * Z
    # For every possible driver current the constant current segment covers
    # both thresholds; the low-state asymptote is on the ohmic branch.
    need(knee1 < a and m > (v1 + shift) / r0, "sink below both thresholds")
    crossing = -c * r1 * log1p(-(v1 - knee0) / (m * r0))
    down = -c * r1 * log1p(-(v1 - a) / (m * r0))
    up = c * r1 * log((v0 - minimum) / (v0 - b))
    permitted = [max(crossing, 1300 + down), period - 600 - up]
    need(permitted[1] >= permitted[0], "empty pulse window")
    if duty is None:
        duty = round(sum(permitted) * 0.5)
    need(permitted[0] <= duty <= permitted[1], "pulse outside window")
    release = (
        maximum + max(0, knee1 - maximum) * exp(-(duty - crossing) / (c * Z)) + 1e-12
    )
    # Use the same receiver's 30 and 70 percent levels for each rise/fall.
    rise = [
        r0 * c * log1p(0.4 * lo / (v1 + shift - 0.7 * lo)),
        r1 * c * log1p(0.4 * hi / (v0 - shift - 0.7 * hi)),
    ]
    fall = [0.4 * lo * c / (M - (v0 - b) / r1), 0.4 * hi * c / (m - (v1 - a) / r0)]
    # Independent passive charging to 70% or 30%, including the hidden parts
    # of each transition. No credit for delay before the opposite edge.
    low = duty - down
    high = period - duty - up
    # Transmitted data on a separate line: change after SCL is below 30%,
    # including a conservative additional 300 ns.
    data = round(0.5 * (down + 300 + min(900, duty - 100) - max(down, up)))
    valid = data + max(down, up)
    margins = dict(
        rise_min=rise[0] - 20,
        rise_max=300 - rise[-1],
        fall_min=fall[0] - 20 * hi / 5.5,
        fall_output_limit=250 - fall[1],
        low=low - 1300,
        high=high - 600,
        data_hold_extra=data - down - 300,
        data_valid=900 - valid,
        data_setup=duty - valid - 100,
    )
    need(min(margins.values()) >= 0, "transition or dwell")
    need(m >= 0.003 and 0.003 * Z <= 0.4 and release + shift <= 0.4, "low level")
    need(minimum >= shift and v1 + shift < lo + 0.3, "voltage screen")
    return dict(
        cap_nf=c,
        rail_v=[lo, hi],
        pull_ohm=[r0, r1],
        reference_v=[-shift, shift],
        leakage_a=[-leak, leak],
        sink_limit_a=drive,
        output_ohm=pull_down,
        output_at_400mv_min_a=min(m, 0.4 / Z),
        output_at_600mv_min_a=min(m, 0.6 / Z),
        asymptotes_v=dict(open=[v0, v1], closed=[minimum, maximum]),
        max_fall_to_30_ns=down,
        max_rise_to_70_ns=up,
        max_time_to_knee_ns=crossing,
        upper_release_v=release,
        drive_low_window_ns=permitted,
        drive_low_ns=duty,
        period_ns=period,
        rise_ns=rise,
        fall_ns=fall,
        low_min_ns=low,
        high_min_ns=high,
        controller_data_offset_ns=data,
        controller_data_valid_latest_ns=valid,
        margins_ns=margins,
    )


def periodic(k):
    # Independent reference: exact three-segment transient in periodic state.
    # Verify monotone inequalities over the endpoint grid. The bounds above
    # are interval inequalities, not extrema inferred from sampling.
    c, t, d = k["cap_nf"], k["period_ns"], k["drive_low_ns"]
    bounds = {}
    first_settle = []
    count = 0
    for v, r, g, limit, z, i in product(
        k["rail_v"],
        k["pull_ohm"],
        k["reference_v"],
        k["sink_limit_a"],
        k["output_ohm"],
        k["leakage_a"],
    ):
        tau = c * r
        e = v - r * i
        floor = (e * z + g * r) / (r + z)
        knee = g + z * limit
        t0 = e - r * limit

        def fall(h, x):
            return tau * log((h - t0) / (x - t0))

        def cycle(h):
            turn = fall(h, knee)
            need(0 < turn < d, "crossover")
            release = floor + (knee - floor) * exp(-(d - turn) * (1 / z + 1 / r) / c)
            out = e - (e - release) * exp(-(t - d) / tau)
            need(
                floor <= release <= k["upper_release_v"] and out > knee, "period range"
            )
            return release, out

        h = e
        for _ in range(4):
            s, h = cycle(h)
        need(abs(cycle(h)[1] - h) < 1e-12, "periodic state")

        def rise(x):
            return tau * log((e - s) / (e - x))

        for supply, ground in product(k["rail_v"], k["reference_v"]):
            low, high = 0.3 * supply + ground, 0.7 * supply + ground
            need(s < knee < low < high < h, "swing")
            first_settle.append(fall(e, low) - fall(h, low))
            row = dict(
                rise=rise(high) - rise(low),
                fall=fall(h, low) - fall(h, high),
                low=d + rise(low) - fall(h, low),
                high=t - d + fall(h, high) - rise(high),
            )
            need(abs(sum(row.values()) - t) < 1e-9, "timing balance")
            for key, val in row.items():
                lim = bounds.setdefault(key, [val, val])
                lim[:] = [min(lim[0], val), max(lim[1], val)]
                if key in ("rise", "fall"):
                    a, b = k[key + "_ns"]
                    need(a - 1e-9 <= val <= b + 1e-9, "transition bounds")
                else:
                    need(val >= k[key + "_min_ns"], "dwell bounds")
            count += 1
    return dict(
        corners=count,
        extrema_ns=bounds,
        first_fall_shift_after_idle_ns=[min(first_settle), max(first_settle)],
        scope="SCL steady train. Idle-to-first fall shifts the initial crossing. Excludes START, STOP, arbitration, line variation and stretching.",
    )


def stress(bus, k):
    # Deliberately adversarial cases. Change physical parameters only in
    # memory, never a production request.
    checks = {
        "slow_pull": (dict(bus, pull_ohm=3300), {}),
        "overload": (dict(bus, bus_pf=250), {}),
        "weak_sink": (bus, dict(drive=(0.001, 0.002))),
        "fast_fall": (bus, dict(drive=(0.003, 0.015), pull_down=(20.0, 30.0))),
        "short_low": (bus, dict(duty=k["drive_low_window_ns"][0] - 0.01)),
        "short_high": (bus, dict(duty=k["drive_low_window_ns"][1] + 0.01)),
        "invalid_ron": (bus, dict(pull_down=(150.0, 160.0))),
    }
    out = {}
    for label, (sample, args) in checks.items():
        try:
            envelope(sample, **args)
        except ValueError as error:
            out[label] = str(error)
        else:
            raise AssertionError(label)
    return out


def run(d, books, mutate):
    data = inspect(d, books)
    need(
        data["substitution"]["fitted"] and data["external_scl_record_present"],
        "target record",
    )
    port = one(x for x in d["mux"]["selected"] if x["unit"].startswith("I2C"))
    connector = one(x for x in d["board"]["parts"] if x["id"] == port["header"])
    for item in ("SCL", "SDA"):
        pin = port["assignments"][item]
        need(connector["bind"][str(pin["header_pin"])] == pin["net"], "connector")
    bus = data["bus"]
    need(bus["bus_pf"] == 120 and bus["total_leakage_ua"] == 20, "load")
    k = envelope(bus)
    corners = periodic(k)
    stronger = envelope(bus, drive=(0.006, 0.008), duty=k["drive_low_ns"])
    need(stronger["output_at_600mv_min_a"] >= 0.006, "higher drive")
    margin = one(x for x in data["external_scl"] if x["stress"] == 0)
    need(
        margin["window_in_model"] and margin["period_ns"] == k["period_ns"],
        "target window",
    )
    need(
        not margin["peer_verified"] and margin["guaranteed_hz"] is None,
        "unknown endpoint",
    )
    limits = k["margins_ns"]
    need(limits["low"] > 0 and limits["high"] > 0, "target dwell")
    ack = margin["data_ack_valid_latest_ns"]
    need(ack <= 900 and k["low_min_ns"] - ack >= 100, "timed ACK")
    phase = corners["first_fall_shift_after_idle_ns"]
    # First falling threshold from idle can be delayed relative to the
    # periodic train. Provide an independent upper bound plus guard time.
    # A longer *first* LOW allows the next launch to follow after >=2500 ns
    # from the first falling crossing. Extra hold does not reduce HIGH.
    guard = ceil(k["max_fall_to_30_ns"])
    need(guard >= phase[-1], "idle shift")
    measured_period = k["period_ns"]
    return dict(
        header=port["header"],
        unit=port["unit"],
        model=k,
        reference=corners,
        status="conditional_periodic_input",
        peer="unknown",
        qualified=False,
        measured=False,
        alternative_sink=dict(
            reference=periodic(stronger),
            model=stronger,
            scope="Table 10 note 4, 6 mA at 0.6 V check in isolation. Same 120 pF load, not a 400 pF claim.",
        ),
        static_model_hz=1e9 / measured_period,
        target_ack_limit_ns=ack,
        conditional_tx_setup_left_ns=k["low_min_ns"] - ack - 100,
        initial_fall_guard_ns=guard,
        source_tolerance_stress=dict(
            ppm=55.0,
            hz=[400000 * (1 + v * 55e-6) for v in (-1, 1)],
            allowed_time_spread_for_simultaneous_floor_and_cap_ns=0.0,
            explanation="Nonzero symmetric clock variation cannot guarantee each period both at most and at least 2500 ns. This stress is separate from the target oscillator.",
        ),
        unresolved=[
            "No installed external controller, output model, clock tolerance or measured jitter.",
            "Steady periodic fixed conditions. No arbitrary cycle-to-cycle parameter change, cable, pin coupling or two-controller synchronization.",
            "20 uA covers the whole dynamic waveform by assumption. Threshold ratios, absolute levels and distributed loading must be verified.",
            "Model addresses only externally clocked input. No on-board 400 kHz generation or guaranteed end-to-end bit rate.",
            "No complete START/STOP, target output slew, pull-down turnoff, peer data-turnaround, clock-stretch or actual service verification.",
        ],
        sources={
            "manual": "NXP UM10204 Rev.7 Tables 10,11 and Fig.38",
            "timing": "STM32F072 DS9826 Rev.6 p.93 (Rev.03 timing coverage only)",
            "profile": d["timing"]["conditions"]["i2c"]["binding"]["timing_sha256"],
        },
        rejected=stress(bus, k) if mutate else {},
    )


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument(
        "--library", type=Path, default=Path(__file__).resolve().parents[1] / "library"
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mutate", action="store_true")
    args = parser.parse_args()
    design, proof = packet(args.package)
    result = run(design, catalogs(args.library, None), args.mutate)
    result["inputs"] = proof
    with args.out.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")
    print(
        proof["revision"],
        result["status"],
        result["model"]["drive_low_window_ns"],
        len(result["rejected"]),
    )
