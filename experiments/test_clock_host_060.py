"""Independent two-node closed-form comparison and port-declaration counterexamples."""

import argparse
from copy import deepcopy
from fractions import Fraction as F
import itertools
import json
from math import exp, sqrt
from pathlib import Path
import clock_host_060 as h

q, need, svc = h.q, h.need, h.svc


def response(c, d, r, v, initial, current, split):
    # Pull at node 0 and a single remote sink at node 1.
    c0, c1 = c * split, c * (1 - split)
    trace = (1 / r + 1 / d) / c0 + 1 / (d * c1)
    det = 1 / (r * d * c0 * c1)
    fast = (trace + sqrt(trace * trace - 4 * det)) / 2
    slow = det / fast

    def pin(index, level):
        z0 = (initial - current) * (r + d * index)
        dz = (current - initial) / c1 if index else 0
        xa = (fast * z0 + dz) / (fast - slow)
        xb = z0 - xa
        eq = v + current * (r + d * index)

        def state(t):
            return eq + xa * exp(-slow * t) + xb * exp(-fast * t)

        left, right = 0.0, 2000.0
        rising = current > initial
        need(
            min(state(left), state(right)) < level < max(state(left), state(right)),
            "test span",
        )
        for _ in range(55):
            mid = (left + right) / 2
            if (state(mid) < level) == rising:
                left = mid
            else:
                right = mid
        return (left + right) / 2

    return pin


def corners(item, raw):
    x = h.wire(raw[0], raw[1])
    v, w = map(float, (x.v, x.w))
    c, d, i = map(float, (x.c, x.d, x.leak))
    turns = item["active_conditions"]
    min_gap = 1000.0
    count = 0
    for r, pull, split, leak in itertools.product(
        map(float, (x.a, x.b)), (v, w), (0.01, 0.5, 0.99), (-i, i)
    ):
        # At 0-minus, remote sink balances the pull and holds the node
        # just above 0 V. Falling is valid through the final crossing,
        # after which the driver may taper to a stationary low.
        initial = (0.02 - pull) / (r + d)
        rise = response(c, d, r, pull, initial, leak, split)
        models = [(rise, True, turns["rise_ns"])]
        for current in raw[2]:
            fall = response(c, d, r, pull, leak, leak - current / 1000, split)
            models.append((fall, False, turns["fall_ns"]))
        for value, up, bands in models:
            for at30, at70, ref30, ref70 in itertools.product(
                (0, 1), (0, 1), (v, w), (v, w)
            ):
                a, b = value(at30, 0.3 * ref30), value(at70, 0.7 * ref70)
                dt = b - a if up else a - b
                need(bands[0] <= dt <= bands[1], "two-node analytical endpoint")
                min_gap = min(min_gap, dt - bands[0], bands[1] - dt)
                count += 1
    return dict(crossings=count, minimum_distance_to_model_ns=round(min_gap, 7))


def controls(package, receipt):
    result = h.audit(package, receipt)
    p = h.j.release.audit(package, receipt)
    fit = svc.load(package)["source"]["timing"]["contract"]["clock_tree"]["selected"]
    original = deepcopy(result)
    port = result["proposed_port"]
    refused = []

    def reject(name, fn):
        try:
            fn()
        except ValueError:
            refused.append(name)
            return
        raise AssertionError(name)

    for k, v in dict(
        external_hz=399999,
        total_pf_each=119,
        external_mode="target",
        common_ground=False,
        steady=False,
        no_stretch=False,
        one_byte=False,
        bits=10,
        no_extra_pulls=False,
        low_ns=[1300, 1420],
        start_ns=599,
        setup_ns=99,
        restart_ns=590,
        stop_ns=599,
        ground_shift_mv=1,
        vol_v=0.5,
        remote_v=[3.1, 3.3],
        pull_v=[3.2, 3.4],
        extra_path_mohm=10,
        valid_ns=901,
        ack_ns=901,
        free_ns=1299,
        iol_ma_at_vol=2,
        peer_peak_ma=26,
        peak_history_ns=0,
        active_domain_v=[1.1, 2.2],
        active_ma=[1.4, 7.5],
        drive_entry_ns=500,
        release_delay_ns=400,
        peer_leak_ua=11,
    ).items():
        reject(k, lambda k=k, v=v: h.validate_offer(port | {k: v}, result))
    reject(
        "assumed installed",
        lambda: h.validate_offer(port | {"installed": True}, result),
    )
    reject(
        "missing load",
        lambda: h.validate_offer(
            {k: v for k, v in port.items() if k != "total_pf_each"}, result
        ),
    )
    need(not h.validate_offer(port, result)["applied"], "self declaration")
    extra = result["additional_port_stress"]
    need(extra["covered"] and not extra["controller_covered"], "off-board case")
    cases = result["cases"]["additional_tick"]
    need(
        not cases["previous"]["necessary_window"]
        and not cases["previous_filter_off"]["necessary_window"]
        and not cases["same_reference_with_260ns"]["necessary_window"]
        and cases["same_reference_filter_off"]["necessary_window"]
        and cases["target_including_260ns"]["necessary_window"]
        and cases["zero_fall_deficit_ns_down"] > 0,
        "guard isolation",
    )
    stats = {}
    timing = h.j.ticks(p["clock"]["ppm_pressure"], F(3, 10))
    lines = []
    for k in h.split.NAMES:
        item = result["lines"][k]
        row = svc.one(x for x in p["lines"] if x["fitted"]["signal"] == k)
        stats[k] = corners(item, (p, row, port["active_ma"]))
        m = h.wire(p, row)
        peak = q(result["drive_history"]["combined_ma"]) / 1000
        lo, hi = [q(x) / 10**6 for x in item["per_line_sink_ua"]]
        need(
            m.decline(peak, lo - F(1, 10**6), hi)[1] > 250
            and m.decline(peak, lo, hi + F(1, 10**6))[0] < 32,
            "neighbor check",
        )
        need(item["one_unjustified_model"]["violates_st03_floor"], "DC substitution")
        reject("negative peak " + k, lambda m=m: m.envelope(F(-1, 1000)))
        reject(
            "above peak " + k,
            lambda m=m, peak=peak: m.decline(peak, F(2, 1000), 2 * peak),
        )
        lines.append(
            h.pressure_line(
                m, row, p, peak, [q(x) / 1000 for x in port["active_ma"]], F(300)
            )[0]
        )
    rx = h.external_bound(fit, timing, *lines, 260)
    # Perturb one controller count on a private negative-control copy.
    altered = fit | {"scll": fit["scll"] + 1}
    svc.same(
        rx, h.external_bound(altered, timing, *lines, 260), "receiver tied to SCLL"
    )
    reject(
        "uncalibrated local divider",
        lambda: h.j.evaluate(altered, timing, lines, F(32), F(32)),
    )
    reject(
        "analog filter changed",
        lambda: h.external_bound(fit | {"analog_filter": True}, timing, *lines, 260),
    )
    svc.same(original, result, "audit mutated")
    svc.same(p["m07"], result["m07"], "M07 promotion")
    return dict(
        rejected=refused,
        numerical=stats,
        status=result["status"],
        identity=result["identity"],
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--package", required=True, type=Path)
    cli.add_argument("--expect-receipt", required=True)
    a = cli.parse_args()
    print(
        json.dumps(
            controls(a.package, a.expect_receipt),
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
        )
    )
