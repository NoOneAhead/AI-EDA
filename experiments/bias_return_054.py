"""Signed PCB-only input-bias reference pressure. Reuse the independent DC factorization."""

from math import isfinite
from regulator_budget_054 import need, unique


def support(coef, pairs, domains, regulators, connector):
    """Tie each LDO input load to its output load once. Units are mA, ohm, mV."""
    from mcu_load_053 import extremes

    need(
        len(coef) == len(pairs) == len(set(pairs)) and all(map(isfinite, coef)),
        "bias matrix",
    )
    entries = dict(zip(pairs, coef, strict=True))

    def gain(a, b):
        return sum(float(entries[pair]) for pair in zip(a, b, strict=True))

    ig = {rail: gain(connector, [r + ".1", r + ".2"]) for r, rail in regulators.items()}
    ie = {rail: gain(connector, [r + ".3", r + ".2"]) for r, rail in regulators.items()}
    lo, hi = extremes(domains, gain, ig)
    for currents, ma in ((ig, 2.0), (ie, 0.00025)):
        for slope in currents.values():
            lo += min(0.0, slope * ma)
            hi += max(0.0, slope * ma)
    need(isfinite(lo) and isfinite(hi) and lo <= 0 <= hi, "invalid signed interval")
    return [lo, hi]


def review(d, pairs, rows, regs, connector, residual):
    audit = d["supply_audit"]
    db = audit["contacts"]
    boot = unique(r for r in db["legs"] if r["net"] == "BOOT0")
    reset = unique(r for r in db["legs"] if r["net"] == "NRST")
    divider = db["boot_divider"]
    nets = d["schematic"]["nets"]
    references = sorted({x[1] for x in audit["supply_groups"]["pairs"].values()})
    source, ret = unique(
        row["source"] for row in audit["domains"] if row["name"] == "controller"
    )
    ground = {boot["rail_pin"], reset["common"]}
    power = {boot["common"], reset["rail_pin"], divider["top"] + ".1"}
    need(
        residual <= 1e-7
        and ground <= set(nets["GND"])
        and power <= set(nets["VCC"])
        and len(references) == 4
        and all(pin in nets["GND"] for pin in references),
        "unmatched bias references",
    )
    records = []
    for pin in sorted(ground | power):
        for reference in references:
            coef = rows[pin] - rows[reference]
            if pin in power:
                # Positive contact voltage relative to this ground minus
                # ideal output voltage between the local regulator pads.
                coef = coef - rows[source] + rows[ret]
            terms = {
                name: support(coef, pairs, audit[name], regs, connector)
                for name in ("domains", "declared_domains")
            }
            records.append(
                dict(
                    pin=pin,
                    reference=reference,
                    rail="VCC" if pin in power else "GND",
                    **terms,
                )
            )
    low = min(r["domains"][0] for r in records)
    high = max(r["domains"][1] for r in records)
    return dict(
        rows=records,
        worst_shift_mv=[low, high],
        coverage_margin_mv=50.0 - max(abs(low), abs(high)),
        pressure="Nonnegative source-to-load assignments with tied inputs, additional 0..2 mA IG and 0..0.25 uA IEN per regulator. Fixed copper at 75 C. Not operating bounds, startup, debugger, package, or contact evidence.",
    )
