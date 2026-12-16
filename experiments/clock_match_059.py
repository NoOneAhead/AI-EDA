"""Detached M06 catalog screen. No candidate has fitted-board credit."""

from fractions import Fraction as Q
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path("experiments").resolve()))
import clock_service_056 as svc  # noqa:E402
import clock_replay_057 as replay  # noqa:E402
import xtal_envelope_057 as xt  # noqa:E402

need = svc.need
WE = "830029914"
WE_SMALL = "830106162701"
TI = "CDCE913PW"
SAM = "SAM E70/S70"
SAM_URL = "https://onlinedocs.microchip.com/oxy/GUID-174CB4CE-C435-49E8-BF01-3B8ABC11F056-en-US-8/"
SOURCES = {
    TI: (
        "https://www.ti.com/lit/ds/symlink/cdce913.pdf",
        "SCAS849I pp.3-6,19-20,25-27",
    ),
    "CDCE706": (
        "https://www.ti.com/lit/ds/symlink/cdce706.pdf",
        "SCAS815I Figure 13, defaults M/N, VCO speed",
    ),
    SAM: (SAM_URL + "GUID-3CCDFA6E-729B-496A-A173-EA366CCAE908_2.html", "Table 58-23"),
    "SAM internal": (
        SAM_URL + "GUID-CCF05A28-8F60-45D5-9675-CAC51825EA35_2.html",
        "Table 58-22",
    ),
    "SAM boot": (SAM_URL + "GUID-26DEAE60-E33F-4A69-8827-42C362C8C6FC.html", "11.1.6"),
    WE: (
        "https://www.we-online.com/components/products/datasheet/830029914.pdf",
        "Rev19 p.2",
    ),
    WE_SMALL: (
        "https://www.we-online.com/components/products/datasheet/830106162701.pdf",
        "Rev11 p.2",
    ),
    **{p: (xt.PAGES[p][2], xt.PAGES[p][3]) for p in [xt.F072, xt.AB, xt.R12]},
}
# Nominal MHz all 8. Temperature -40..+85. The third ppm component is
# only a sensitivity to aging and the 830029914 value is explicitly typical.
RESONATORS = {
    xt.AB: dict(esr=100, co=7, cl=18, dl=100, ppm=[20, 30, 5]),
    xt.R12: dict(esr=100, co=5, cl=12, dl=300, ppm=[20, 30, 2]),
    WE: dict(esr=40, co=7, cl=16, dl=500, ppm=[30, 50, 5]),
    WE_SMALL: dict(esr=150, co=7, cl=16, dl=100, ppm=[20, 30, 3]),
}


def motional(p, load_milli_pf):
    """Same high-reactance branch as xtal_envelope_057; no gm requested."""
    r = Q(p["esr"])
    load = Q(load_milli_pf, 1000)
    f = 8_000_000 * (1 + Q(sum(p["ppm"]), 10**6))
    need(min(r, f, load, p["dl"]) > 0 and p["co"] >= 0, "crystal domain")
    b = 2 * xt.PI1 * f * (load + p["co"]) / 10**12
    t = 1 - 4 * (r * b) ** 2
    need(t > 0, "high reactance")
    g = 2 * r * b * b / (1 + xt.root_floor(t))
    return dict(pmax=Q(p["dl"]), g=g, k=1 / (4 - 3 * r * g))


def ti(p):
    # Y1 enabled by S0=1, XO source, M1=1, MUX1=1, Pdiv1=1.
    # This is a screening pressure, not an estimate of the pin swing.
    x = p["cl"] * 1000
    net = motional(p, x)
    trial = xt.power(net, 1.9, 1.9)

    def within(n):
        return xt.power(motional(p, n), 1.9, 1.9)["sufficient_in_single_mode"]

    # Refer only to physically meaningful span 10-30 pF for this search.
    low, high = 10000, 30001
    if not within(low):
        low = None
    else:
        while low + 1 < high:
            m = (low + high) // 2
            if within(m):
                low = m
            else:
                high = m
    return dict(
        esr_margin_ohm=100 - p["esr"],
        load_delta_pf=p["cl"] - 11.5,
        low_frequency_pressure_hz=8_000_000 - 8 * sum(p["ppm"]),
        nominal_load_two_pin_periodic=trial,
        common_swing_vpp_ceiling_down=xt.symmetric_limit(net),
        last_screened_load_pf=None if low is None else low / 1000,
        mounted_gain=None,
        drive_guarantee=None,
        bypass_duty_evidence=None,
    )


def sam(p):
    # 58-23 for SAM E70/S70. No extrapolation of startup time from other frequencies.
    errors = []
    if p["esr"] > 140:
        errors.append("ESR")
    if p["co"] > 7:
        errors.append("Cshunt")
    if not 12.5 <= p["cl"] <= 17.5:
        errors.append("CL")
    if p["dl"] < 30:
        errors.append("drive")
    return dict(
        ruled_out_by=errors,
        cm_ff_required=[1.6, 8],
        cm_ff_guarantee=None,
        esr_margin_ohm=140 - p["esr"],
        power_margin_uw=p["dl"] - 30,
        shunt_margin_pf=7 - p["co"],
        external_each_pf_before_pcb=[2 * p["cl"] - 21, 2 * p["cl"] - 15],
        mounted_gain=None,
        oscillator_8mhz_startup_max_ms=None,
    )


def audit(package, receipt):
    need(type(receipt) is str and len(receipt) == 64, "trusted receipt")
    base = replay.current_inputs(Path(package), receipt)
    p = svc.load(package)
    b, _, _ = svc.inspect(p, svc.feedback.catalogs(svc.LIB, None))
    src = p["source"]
    t = src["timing"]
    ref = t["startup_at_rated_load"]
    need(
        b["crystal"]["mpn"] == xt.AB
        and p["identity"] == base["identity"]
        and b["stimulus"]["hse_hz"] == 8000000
        and b["crystal"]["load_pf"] == RESONATORS[xt.AB]["cl"]
        and t["drive"]["max_uw"] == RESONATORS[xt.AB]["dl"]
        and t["drive"]["esr_max_ohm"] == RESONATORS[xt.AB]["esr"]
        and t["contract"]["fitted_proof"]["binding"]["controller"] == xt.F072
        and ref["gm_min_ma_v"] == 10
        and ref["load_pf"] == 18,
        "installed board change",
    )
    active = RESONATORS[xt.AB]
    nominal = xt.bound(
        dict(active, hz=8000000, ppm=[0]), dict(gmin_ms=10), active["cl"]
    )
    svc.near(float(nominal["start"]), ref["gain_ratio"])
    rows = [
        dict(part=k, crystal=v, cdce913=ti(v), sam=sam(v))
        for k, v in RESONATORS.items()
    ]
    # Reject two tempting substitutions and the unsupported 1.9 Vpp drive claim.
    need(
        "ESR" in sam(RESONATORS[WE_SMALL])["ruled_out_by"]
        and "CL" in sam(active)["ruled_out_by"]
        and "drive" in sam(dict(RESONATORS[WE], dl=29))["ruled_out_by"]
        and ti(RESONATORS[xt.R12])["drive_guarantee"] is None,
        "counterexamples",
    )
    pll = [Q(8 * n, m) for n, m in [(8, 1), (250, 27), (3136, 375)]]
    need(max(pll) < 80, "default VCO")
    return dict(
        schema="DetachedClockMatch/1",
        status="SCREEN_ONLY",
        installed=p["identity"],
        m06=base["oscillator"],
        m07=base["service"],
        hardware=base["signal"]["hardware"],
        startup_at_rated_load=ref,
        selected_alternate=None,
        sources=SOURCES,
        ti_variant=TI,
        ti_supply_v=[1.7, 1.9],
        ti_vddout_v=[2.3, 3.6],
        candidate_supply_network=None,
        cdce706_default_pll_mhz=[float(x) for x in pll],
        rows=rows,
        scope=[
            "Detached 8 MHz candidates only. No crossing of oscillator, board, CAM or boot evidence.",
            "1.9 Vpp per terminal is an independent pressure, not guaranteed by the 1.9 V supply. Single-mode periodic steady state only.",
            "No extrapolation of DC or 100 MHz PLL duty figures to the 8 MHz bypass.",
            "All ppm totals include aging pressure. In particular WE 830029914 aging is typical at 25 C.",
            "A 10-30 pF sensitivity scan uses the high-reactance single-mode relation independently at each load. No frequency-pulling or actual-load guarantee.",
            "SAM drive limit applies only for crystals within the allowed domain. None has a proven motional-capacitance range here.",
        ],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--expect-receipt", required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            audit(args.package, args.expect_receipt), sort_keys=True, allow_nan=False
        )
    )
