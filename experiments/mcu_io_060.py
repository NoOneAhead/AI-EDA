"""Cross-field consistency for the reviewed 058 controller IO model.

Only audit() takes a real package through the pinned 058 manifest. Synthetic
tests call decide() directly. No new source or static operating mode is inferred.
"""

from pathlib import Path

import mcu_io_058 as base
from endpoint_rules_058 import band, need

summary = base.summary
context = base.context


def _extend(report, binding, row):
    """Add necessary checks only to an actual matching joint row."""
    need(
        report["review_sha256"] == (base.replay.checksum(row) if row else None),
        "IO binding changed",
    )
    if row is None:
        return report

    values = {k: band(v["interval"]) for k, v in row["bands"].items()}

    def add(prefix, rule, status, **detail):
        code = prefix + "/" + rule
        need(code not in report["checks"], "duplicate consistency rule")
        report["checks"][code] = dict(status=status, **detail)
        if status != "PASS":
            report["failed" if status == "FAIL" else "pending"].append(code)

    def get(prefix, key):
        return values.get(prefix + "/" + key)

    def swing(key, node):
        low, high = (get(key, k + "_at_" + node + "_v") for k in ("low", "high"))
        if low is None or high is None:
            return None  # the underlying sheet records every omitted scalar
        lo, hi = high[0] - low[1], high[1] - low[0]
        state = "FAIL" if hi <= 0 else "UNKNOWN" if lo <= 0 else "PASS"
        add(key, node + "_swing_v", state, interval_v=[float(lo), float(hi)])
        return lo, hi

    for name in binding["switch"]["contacts"]:
        # No lifetime target is invented. A declared inactive-only contact or
        # no dynamic coverage cannot establish either active switch function.
        for key in (
            "activation_cycles",
            "dynamic_rated_cycles",
            "inrush_ma",
            "inrush_uj",
            "pulse_rating_ma",
            "pulse_rating_uj",
        ):
            x = get(name, key)
            if x is None:
                continue
            duty = key in ("activation_cycles", "dynamic_rated_cycles")
            covered = x[1] >= 1 if duty else x[1] > 0
            add(
                name,
                key + "_coverage",
                "PASS" if covered else "UNKNOWN",
                upper=float(x[1]),
            )

    for unit, signals in binding["ports"].items():
        for signal, wire in signals.items():
            for direction in wire["directions"]:
                key = ".".join((unit, signal, direction))
                driver = swing(key, "driver")
                rx = swing(key, "receiver")
                low = get(key, "low_path_delta_v")
                high = get(key, "high_path_delta_v")
                if low and high:
                    # The 058 transfer check already includes both signed
                    # ground offsets. A path which must enlarge the swing in
                    # wire coordinates needs a separate bias/active model.
                    gain = high[0] - low[1]
                    add(
                        key,
                        "passive_path",
                        "UNKNOWN" if gain > 0 else "PASS",
                        minimum_excess_v=float(gain),
                    )

                cap = get(key, "load_pf")
                current = get(key, "current_ma")
                ratings = {k: get(key, k + "_rating_ma") for k in ("sink", "source")}
                if cap:
                    add(
                        key,
                        "active_load",
                        "PASS" if cap[1] > 0 else "UNKNOWN",
                        maximum_pf=float(cap[1]),
                    )
                if current:
                    add(
                        key,
                        "active_current",
                        "PASS" if current[1] > 0 else "UNKNOWN",
                        maximum_ma=float(current[1]),
                    )
                if not (driver and rx and cap and all(ratings.values())):
                    continue
                active = min(cap[0], driver[0], rx[0]) > 0
                both_zero = all(x[1] == 0 for x in ratings.values())
                covered = all(x[0] > 0 for x in ratings.values())
                add(
                    key,
                    "active_driver",
                    "FAIL"
                    if active and both_zero
                    else "PASS"
                    if covered
                    else "UNKNOWN",
                )

                # Only the clock has one guaranteed charge/discharge per full
                # period. Data baud is not a transition frequency. For a direct
                # driver and one effective load, C[pF] dV[V] f[Hz] * 1e-9
                # is a necessary average per-polarity current in mA. No edge
                # peak, transient lifetime or concurrent load is inferred.
                rate = get(unit, "clock_hz")
                if (unit, signal, direction) != ("SWD", "SWCLK", "in") or not rate:
                    continue
                if min(cap[0], rx[0], rate[0]) < 0:
                    continue  # invalid original ranges already block
                lower, upper = (cap[i] * rx[i] * rate[i] / 10**9 for i in range(2))
                for side, rated in ratings.items():
                    state = (
                        "FAIL"
                        if rated[1] < lower
                        else "UNKNOWN"
                        if rated[0] < upper
                        else "PASS"
                    )
                    add(
                        key,
                        side + "_charge_ma",
                        state,
                        required_ma=[float(lower), float(upper)],
                        guarantee_ma=float(rated[0]),
                        ceiling_ma=float(rated[1]),
                    )
                if current:
                    # A merely static demand may omit the dynamic load. Treat
                    # this as incomplete scope unless a rating is contradicted.
                    add(
                        key,
                        "clock_current_scope",
                        "UNKNOWN" if current[1] < upper else "PASS",
                        required_upper_ma=float(upper),
                    )
    report["status"] = (
        "FAIL"
        if report["failed"] or report["static_failures"]
        else "UNKNOWN"
        if report["pending"]
        else "PASS"
    )
    return report


def decide(binding, rows, static):
    result = base.decide(binding, rows, static)
    return _extend(result, binding, base.reviewed(rows, binding))


def audit(package, expected_receipt):
    out = base.audit(package, expected_receipt)
    # Keep the original computation and verify the source table independently
    # before adding rules. Never accept a package-supplied review.
    book = base.read(base.MANIFEST)
    base.catalog(book)
    row = base.reviewed(book["reviewed"], out["binding"])
    _extend(out["review"], out["binding"], row)
    out["schema"] = "ControllerIOReview/2"
    here = Path(__file__).resolve()
    out["methods"][here.name] = base.sha(here)
    return out


def controls(package, expected_receipt):
    """Run the unchanged historical test harness against the new functions."""
    from types import SimpleNamespace
    from unittest.mock import patch
    import endpoint_controls_058 as tests

    # Only replace the test module's local target during these unit tests.
    # Production lookups, manifest, package and review registry stay intact.
    target = SimpleNamespace(
        **{k: getattr(base, k) for k in ("catalog", "SW", "reviewed", "context")},
        audit=audit,
        decide=decide,
    )
    with patch.object(tests, "review", target):
        return tests.run(Path(package), expected_receipt)
