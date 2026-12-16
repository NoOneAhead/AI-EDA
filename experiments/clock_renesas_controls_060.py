"""Independent arithmetic checks and report integrity controls. No trace generation."""

from argparse import ArgumentParser
from copy import deepcopy
from fractions import Fraction as F
import json
import math
from pathlib import Path

import clock_renesas_060 as t


def controls(package, receipt):
    report = t.assess(package, receipt)
    t.verify(package, receipt, report)
    rejected = []

    def reject(name, call):
        try:
            call()
        except ValueError:
            rejected.append(name)
        else:
            raise AssertionError(name)

    def pin(old, new):
        p = deepcopy(t.PINS)
        p[old] = new
        t.ports(p)

    reject("supply", lambda: pin("EXTAL", [11, "P212"]))
    reject("uart alias", lambda: pin("RXD0", [35, "P110"]))
    reject("SCI SCL0", lambda: pin("SCL0_A", [13, "P410"]))
    reject("P408 not group A", lambda: pin("SCL0_A", [15, "P408"]))
    reject("SCLE disabled", lambda: t.pair_ticks(9, 26, 0, 4, 0))
    reject("NF lower", lambda: t.pair_ticks(4, 26, 0, 4))
    reject("BRL overflow", lambda: t.pair_ticks(9, 32, 0, 4))
    reject("bad CKS", lambda: t.pair_ticks(9, 25, 8, 4))
    reject("bad filter", lambda: t.pair_ticks(11, 24, 1, 5))
    reject("PLL step", lambda: t.tree(8000000, 55, 24.75))
    reject("PLL nominal high", lambda: t.tree(8000000, 55, 25.5))
    reject("PLL source", lambda: t.tree(7999999, 55, 24))
    reject(
        "different rate", lambda: t.master(25000000, 55, [120, 160], [32, 250], 390000)
    )
    reject("reversed edge", lambda: t.master(25000000, 55, [220, 120], [32, 250]))
    reject(
        "foreign receipt",
        lambda: t.assess(package, ("1" if receipt[0] == "0" else "0") + receipt[1:]),
    )
    # Round-trip comparisons, including a misleading 0/1 boolean replacement.
    for path, value in [
        (("baseline", "frozen", "role"), "controller"),
        (("baseline", "frozen", "total_pf"), 100),
        (("assignment", "new_board_verified"), True),
        (("assignment", "pins", "SCL0_A", 0), 15),
        (("status",), "PASS"),
        (("resonators", "candidates", 1, "actual_motional_ma"), 0.01),
        (("resonators", "candidates", 0, "covers_pressure_c"), True),
        (("master", "bus_window", "integer_outer_box_overlap"), 0),
        (("master", "bus_window", "ticks_for_no_overspeed_min"), 47),
        (("clocks", "same_ppm_pressure", "literal_output_range_covered"), True),
        (("clocks", "reduced_unrated_icc", "nominal_icc_formula_max_ma"), 38),
        (("pull", "parallel_low_screen", "lines", "SDA", "avg_100us_ma_up"), 1),
        (("input_only", 0, "ack_and_output_verified"), True),
        (("sources", "R01UH0892EJ0150", "sha256"), "0" * 64),
    ]:
        x = deepcopy(report)
        node = x
        for k in path[:-1]:
            node = node[k]
        node[path[-1]] = value
        reject(str(path), lambda: t.svc.same(x, report, str(path)))
    caps = report["resonators"]["load_caps"]
    t.need(
        caps["extra_load_needed_at_exact_center_pf"] == [3.95, 4.05]
        and not caps["exact_center_for_every_part_at_one_fixed_parasitic"],
        "load correlation",
    )
    # All four synchronous formulas independently constructible (eqs. 2..5).
    n = 0
    for cks in range(8):
        for nf in range(5):
            for hi in range(0 if nf == 0 else nf + 1, 32):
                for lo in range(0 if nf == 0 else nf + 1, 32):
                    h, lw = t.pair_ticks(hi, lo, cks, nf)
                    v = (hi + lo + 2 * nf + 4) * (1 << cks) + 2 * (cks == 0)
                    t.need(h + lw == v and h - lw == (hi - lo) * (1 << cks), "period")
                    n += 1
    # Table 28.8 400 kbps example, 50 MHz, CKS=1, two filter stages.
    t.need(t.pair_ticks(11, 29, 1, 2) == (30, 66), "T28.8")
    t.need(20 * sum(t.pair_ticks(11, 29, 1, 2)) + 580 == 2500, "example edge sum")
    t.need(
        t.receiver(25000000, 55, 400)["conditional_window"]
        and "cb" in t.receiver(25000000, 55, 401)["failed"],
        "Cb",
    )
    t.need(
        set(report["input_only"][1]["failed"]) == {"setup", "high"}
        and report["input_only"][0]["conditional_window"],
        "input timing",
    )
    t.need(
        t.tree(8000000, 0, 25)["literal_output_range_covered"]
        and not t.tree(8000000, 1, 25)["literal_output_range_covered"],
        "clamp",
    )
    t.need(
        not report["resonators"]["candidates"][0]["covers_pressure_c"]
        and report["resonators"]["candidates"][1]["covers_pressure_c"],
        "operating not storage temperature",
    )
    s = report["master"]["bus_window"]
    a, b = map(t.q, s["rise_ns"])
    f = F(25000000)
    p = t.q(report["clocks"]["same_ppm_pressure"]["pressure_ppm"]) / 1000000
    c = 20 * t.q(report["baseline"]["rails_v"][0]) / F(11, 2)
    ticks = range(1, 500)
    # Deliberately enumerate the count superset, independently of BR* selection.
    within = [k for k in ticks if F(k * 10**9) / (f * (1 + p)) + a + c >= 2500]
    sufficient = [k for k in ticks if F(k * 10**9) / (f * (1 - p)) + b + 300 <= 2500]
    t.need(
        s["ticks_for_no_overspeed_min"] == min(within)
        and s["ticks_for_min_service_max"] == max(sufficient)
        and not set(within).intersection(sufficient),
        "enclosure",
    )
    grid = report["sweep"]
    t.need(
        grid["full_clock_covered_cases"] == 0
        and grid["input_and_parent_ticks_outer_overlap_cases"] == 0,
        "grid",
    )
    brute = []
    for hz in range(100000000, 200000001, 4000000):
        for expo in range(7):
            x = F(hz, 2**expo)
            if x > 50000000:
                continue
            for cks in range(8):
                # Tightest active input inequality in this range is SDA setup.
                if x * (1 - t.q(grid["pressure_ppm"]) / 1000000) >= 20000000 * 2**cks:
                    brute.append((hz, 2**expo, cks))
    rows = [
        (r["multiplier"] * 8000000, r["pclk_div"], k)
        for r in grid["conditional_rows"]
        for k in r["receiver_cks"]
    ]
    t.need(rows == brute, "reference domain")
    x = report["master"]["point"]
    tau = (
        report["pull"]["trial"]["ohm"] * report["baseline"]["frozen"]["total_pf"] / 1000
    )
    rise = tau * math.log(7 / 3)
    t.need(x["rise_ns"][0] < rise < x["rise_ns"][1], "bounded log")
    for trial in x["assumed_falls"]:
        fall = trial["fall_ns"]
        a, b = trial["necessary_parent_ticks"]
        t.need(a < (2500 - fall - rise) / 40 < b and math.ceil(a) > b, "point")
    trial = report["pull"]["parallel_low_screen"]
    av = trial["lines"]["SDA"]["avg_100us_ma_up"]
    t.need(av <= 2 and not report["pull"]["trial"]["rc059_screen_and_2ma"], "current")
    return dict(
        rejected=len(rejected),
        synchronous_pairs=n,
        immutable_receipt=receipt,
        inequalities_replayed=True,
        wrong_receipt_rejected=True,
    )


if __name__ == "__main__":
    cli = ArgumentParser()
    cli.add_argument("package", type=Path)
    cli.add_argument("receipt")
    args = cli.parse_args()
    print(json.dumps(controls(args.package, args.receipt), sort_keys=True))
