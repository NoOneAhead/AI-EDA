"""Read-only, independent leakage evidence for a split regulated MCU.
Requires the existing mcu_load_053 and mcu_demand_054 checks on PYTHONPATH.
"""

from argparse import ArgumentParser
import json
from hashlib import sha256
from pathlib import Path
from math import fsum, isfinite, isclose

import mcu_demand_054 as demand
import mcu_load_053 as loads
from mcu_supply_f0 import references

# Manufacturer catalogue (uF, rated V, independent IR minimum Mohm, footprint).
TDK = {
    "C2012X7R1E475K125AB": (4.7, 25, 106, "0805"),
    "C2012X7R2A104K125AA": (0.1, 100, 5000, "0805"),
    "C2012X7R1E105K125AB": (1.0, 25, 500, "0805"),
    "C1005X7R1H103K050BB": (0.01, 50, 10000, "0402"),
}
PRODUCT = "https://product.tdk.com/en/search/capacitor/ceramic/mlcc/info?part_no="
SPEC = "https://product.tdk.com/en/system/files/dam/doc/product/capacitor/ceramic/mlcc/specification/mlccspec_commercial_general_midvoltage_en.pdf"
REVIEWED = "054c4226bc110ec728aa29d0a954d97223ebd6885264f3df64eda4cbd7de421a"
F0_DIGEST = "6d6f6adbde7d3ff30c022b1b43c8d3ac53f01fc7f7aca84d7d00cb25e7310b9a"
ST = "https://www.st.com/resource/en/datasheet/stm32f072c8.pdf"
ST_HASH = "b01391f094699aeb6a4d952b587c06d13a81a0d300161342efa0534f6695ef08"


def need(ok, msg):
    if not ok:
        raise ValueError("E_LEAK " + msg)


def numeric(n):
    return type(n) in (int, float) and isfinite(n)


def close(a, b):
    return numeric(a) and numeric(b) and isclose(a, b, abs_tol=1e-12, rel_tol=1e-12)


def verified():
    base = Path(demand.__file__).resolve().parents[1] / "library"
    path = base / "mcu_supply" / "parts.json"
    raw = path.read_bytes()
    need(
        sha256(raw).hexdigest()
        == path.with_suffix(".sha256").read_text().strip()
        == REVIEWED,
        "supply review",
    )
    cfg = json.loads(raw)["interfaces"]
    clk = (base / "timing" / (demand.F0 + ".json")).read_bytes()
    need(sha256(clk).hexdigest() == F0_DIGEST, "F0 timing review")
    return cfg, json.loads(clk)


def component(mpn, high):
    uf, rated, ir, case = TDK[mpn]
    need(close(ir, loads.IR_MOHM[mpn]), "historical IR mismatch")
    return dict(
        mpn=mpn,
        source=PRODUCT + mpn,
        nominal_uf=uf,
        rated_v=rated,
        ir_min_mohm=ir,
        case=case,
        nameplate_temperature_c=[-55, 125],
        applied_max_v=high,
        within_voltage_and_temperature_classes=(
            0 < high <= rated and -55 <= demand.TEMP[0] <= demand.TEMP[1] <= 125
        ),
        upper_ua_only_at_rated_60s_test=rated / ir,
        conditional_ua_if_ir_retained_at_rail=high / ir,
    )


def reference(d, pins, claimed):
    m = d["mux"]["controller"]
    [slot] = [z for z in d["mux"]["selected"] if z["unit"] == "SWD"]
    h = slot["header"]
    t = h + ".1"
    port = d["headers"][slot["interface"]]
    need(
        port["id"] == h
        and port["pins"][:2] == ["VCC", "GND"]
        and pins[t] == "VCC"
        and pins[h + ".2"] == "GND",
        "SWD reference",
    )
    for signal, idx, role in (("SWDIO", 34, "io"), ("SWCLK", 37, "input")):
        r = slot["assignments"][signal]
        pin = m + "." + str(idx)
        head = h + "." + str(r["header_pin"])
        need(
            r["pad"] == idx
            and r["role"] == role
            and pins[pin] == pins[head] == r["net"]
            and set(d["schematic"]["nets"][r["net"]]) == {pin, head},
            "SWD actual pins",
        )
    tap = claimed["VCC"]["branches"][t]
    need(tap["scope"] == demand.TAP, "reference kind")
    return dict(
        pad=t,
        mpn=tap["mpn"],
        approved_ma=tap["max_ma"],
        unresolved="Probe and harness identity, reference input limit, ground offset and no backdrive. A connector rating is not a load.",
        three_conductor_conditional=dict(
            source="https://pip-assets.raspberrypi.com/categories/885-raspberry-pi-debug-probe/documents/RP-008189-DS-1-debug-connector-specification.pdf",
            external_reference_ma_if_no_conductor=0,
            qualification="No 3.63 V zero-current powered-off proof. Not used for generic headers.",
        ),
    )


def reset(d, pins, claimed):
    group = d["schematic"]["nets"]["NRST"]
    bom = d["schematic"]["bom"]
    contact = d["supply_audit"]["contacts"]
    [leg] = [r for r in contact["legs"] if r["net"] == "NRST"]
    bias = leg["bias"]
    switch = leg["switch"]
    series = leg["series"]
    tap = d["headers"]["debug"]["id"] + ".5"
    pin = d["mux"]["controller"] + ".7"
    [pad] = [x for x in group if bom[x.split(".")[0]] in TDK]
    cap, n = pad.split(".")
    need(
        n == "1"
        and pins[cap + ".2"] == "GND"
        and set(group) == {bias + ".2", series + ".2", tap, pin, pad}
        and set(d["schematic"]["nets"][leg["leg"]]) == {leg["contact"], series + ".1"}
        and pins[leg["common"]] == "GND"
        and leg["common"].split(".")[0] == switch
        and pins[bias + ".1"] == "VCC"
        and bom[cap] == "C2012X7R2A104K125AA",
        "reset path",
    )
    pull = claimed["VCC"]["branches"][bias + ".1"]
    mn, mx = demand.resistance(bom[bias])
    lo, hi = demand.VOUT
    need(
        pull["scope"] == "series_resistance" and close(pull["max_ma"], 1000 * hi / mn),
        "reset pull counted once",
    )
    need(
        contact["conditions"]["nrst_high"] == [0.445, 0.398]
        and contact["reference_allowance_mv"] == 50
        and contact["signal_allowance_ohm"] == 1,
        "reset screen",
    )
    threshold = 0.445 * hi + 0.398
    budget = (lo - 0.05 - threshold) / (mx + 1) * 1e6
    return dict(
        component=cap,
        terminal=pad,
        part=component(bom[cap], hi + 0.05),
        external_path_covered_by=bias + ".1",
        existing_path_upper_ma=pull["max_ma"],
        internal_pull_owner=pin,
        insert_new_rail_branch=False,
        max_total_sink_ua_for_high_without_internal_pull=budget,
        conditions="Static only. Allow 50 mV reduction at the low supply and 1 ohm extra path. MCU, cable, contact and dielectric sink currents share this limit. Internal pull excluded as a benefit. No claim of a dielectric limit, no transient input assertion.",
    )


def controller(d, clock, claimed):
    chip = d["mux"]["controller"]
    ctrl = d["supply_audit"]["source"]["controller"]
    need(
        ctrl["mpn"] == demand.F0 == d["schematic"]["bom"][chip]
        and ctrl["source_sha256"] == ST_HASH
        and ctrl["source"] == ST,
        "controller grade",
    )
    pads = sorted(chip + "." + str(i) for i in [1, 9, 24, 36, 48])
    term = claimed["VCC"]["branches"]["+".join(pads)]
    p = clock["current"]
    hz = ctrl["stress_hclk_mhz"]
    i = p["mhz"].index(hz)
    j = ctrl["flash_hclk_mhz"].index(hz)
    need(
        term["scope"] == demand.MCU
        and ctrl["flash_ma"][j] == p["vdd_max_ma"][i]
        and ctrl["analog_ua"][j] == p["vdda_max_ua"][i]
        and ctrl["ivdd_absolute_ma"] == 120
        and ctrl["hse"]["startup_max_ma"] == 8.5,
        "current contexts",
    )
    return dict(
        source=ST,
        locator="DS9826 rev 6 T22, T29/30, T33, T39",
        pads=pads,
        approved_ma=term["max_ma"],
        sensitivity_hclk_mhz=hz,
        declared_sample_ma=d["source"]["core_ma"],
        absolute_stress_ma=ctrl["ivdd_absolute_ma"],
        bypass_only_ma=[p["vdd_max_ma"][i], p["vdda_max_ua"][i] / 1000],
        typical_8mhz_crystal_ma=[
            ctrl["crystal_typ_3v3_ma"][j],
            ctrl["crystal_typ_3v3_analog_ua"][j] / 1000,
        ],
        hse_partial_startup_ma=ctrl["hse"]["startup_max_ma"],
        missing="Joint crystal, IO switching, external drive, internal pulls and VBAT under simultaneous operation.",
    )


def comparisons(high, limits):
    new = "C2012X7R1A475K125AC"
    return [
        dict(
            mpn=new,
            source=PRODUCT + new,
            status="Production",
            case="0805",
            nominal_uf=4.7,
            rated_v=10,
            ir_min_mohm=21,
            nameplate_temperature_c=[-55, 125],
            upper_ua_at_test=10 / 21,
            conditional_ua=high / 21,
            ratio_to_old_if_both_ir_retained=106 / 21,
            decision="No operating IR gain. Re-evaluate capacitance bias, lifetime, ESR, geometry and production if changed.",
        ),
        dict(
            mpn="TPSA475K010R1400",
            source="https://datasheets.kyocera-avx.com/TPS.pdf",
            locator="TPSA475*010#1400, pp.5,10,11. K/10%, R/reel. Verify orderability separately.",
            case="A 3216",
            nominal_uf=4.7,
            polar=True,
            rated_v_through_85c=10,
            rated_v_at_125c=7,
            dcl_ua_at_25c_rated_5min=0.5,
            dcl_ua_at_85c_test_step_15min=0.5 * 10,
            dcl_ua_at_125c_test_step_15min=0.5 * 12.5,
            esr_mohm_at_100khz_25c=1400,
            max_spec_over_required_esr_ratio=1400 / limits["c_out_esr_max_mohm"],
            decision="Maximum specified ESR cannot certify the regulator requirement. Test steps do not bound all duty. Larger polarized footprint, surge and reverse bias unverified.",
        ),
    ]


def assess(d):
    cfg, clock = verified()
    p = d["supply_audit"]
    references(d)
    ledger = demand.verify(d)
    rails = ledger["rails"]
    previous = loads.passive(d)
    need(
        d["source"]["ambient_c"] == [0, 45]
        and d["source"]["max_rise_c"] == 30
        and d["board"]["ground"] == "GND",
        "ambient",
    )
    need(p["source"]["ceramic"] == cfg["ceramic"], "dielectric book")
    q = d["schematic"]
    bom = q["bom"]
    pins = {pad: k for k, z in q["nets"].items() for pad in z}
    parts = {x["id"]: x for x in d["board"]["parts"]}
    need(
        len(parts) == len(d["board"]["parts"])
        and {k: x["mpn"] for k, x in parts.items()} == bom
        and {k + "." + i: v for k, x in parts.items() for i, v in x["bind"].items()}
        == pins,
        "board binding",
    )
    bypass = {x["pad"]: x for x in p["capacitors"]["bypass"]}
    near = {pad: supply for pad, supply, *_ in d["bypass"]}
    need(
        len(bypass) == len(p["capacitors"]["bypass"])
        and len(near) == len(d["bypass"])
        and {k: v["supply"] for k, v in bypass.items()} == near,
        "bypass multiplicity",
    )
    direct = {k for k, v in pins.items() if v in rails and bom[k.split(".")[0]] in TDK}
    need(direct == set(near), "bypass coverage")
    for cap, name in bom.items():
        if name in TDK:
            need(
                pins[cap + ".1"] in {"VCC", "VEXT", "VIN", "NRST"}
                and pins[cap + ".2"] == "GND",
                "partial MLCC coverage",
            )
    result = {}
    for rail in ("VCC", "VEXT", "VIN"):
        high = (demand.VIN if rail == "VIN" else demand.VOUT)[1]
        items = {}
        for pad in sorted(k for k in direct if pins[k] == rail):
            ref, n = pad.split(".")
            part = bom[ref]
            record = rails[rail]["branches"][pad]
            b = bypass[pad]
            need(
                n == "1"
                and pins[ref + ".2"] == "GND"
                and pins[b["supply"]] == rail
                and b["id"] == ref
                and b["mpn"] == part == record["mpn"]
                and record["scope"] == demand.CAP
                and close(b["nominal_uf"], TDK[part][0])
                and TDK[part][0] == cfg["rail_uf"][part],
                "capacitor identity or polarity",
            )
            item = component(part, high)
            item.update(supply=b["supply"], approved_ma=record["max_ma"])
            items[pad] = item
        want = previous["capacitors"][rail]
        total = fsum(i["conditional_ua_if_ir_retained_at_rail"] for i in items.values())
        uf = fsum(i["nominal_uf"] for i in items.values())
        need(
            items
            and close(total, want["conditional_ua"])
            and close(uf, want["nominal_uf"])
            and want["reference_ir_mohm"]
            == {k.split(".")[0]: i["ir_min_mohm"] for k, i in items.items()},
            "historical recomputation",
        )
        unmet = [k for k, i in items.items() if i["approved_ma"] is None]
        approved = None if unmet else fsum(i["approved_ma"] for i in items.values())
        result[rail] = dict(
            items=items,
            nominal_uf=uf,
            point_sum_ua_at_different_test_voltages=fsum(
                i["upper_ua_only_at_rated_60s_test"] for i in items.values()
            ),
            conditional_ua=total,
            approved_leakage_ma=approved,
            missing=unmet,
            nominal_charge_uc=uf * high,
            nominal_energy_uj=uf * high**2 / 2,
            dynamic_peak_a=None,
        )
    return dict(
        schema="MCULeakage/1",
        direct_output_count=sum(len(result[k]["items"]) for k in ("VCC", "VEXT")),
        indirect_reset_count=1,
        wiring_inferred_from="schematic.nets, board.parts.bind, supply_audit.capacitors.bypass, bypass, verified ledger",
        separate_clock_caps=sorted(
            k for k, m in bom.items() if m == "C0805C150F5GACTU"
        ),
        board=d["key"],
        library_sha256=REVIEWED,
        time_card_sha256=F0_DIGEST,
        rails=result,
        reset=reset(d, pins, rails),
        swd=reference(d, pins, rails),
        controller=controller(d, clock, rails),
        unknown=ledger["output_missing"],
        operating_upper_ma=ledger["output_upper_ma"],
        alternatives=comparisons(demand.VOUT[1], p["regulation"]["limits"]),
        test_condition=dict(
            source=SPEC,
            locator="GC11010030 table 1 #2, #7, #15/16 and note, PDF pp.7,8,12,13",
            rated_bias_seconds=60,
            class2_deage_applies_to_items=[7, 11, 12, 13, 14],
            class2_deage_c=[140, 150],
            conditioning_hours=1,
            recovery_hours=[22, 26],
            hot_life_h=[1000, 1048],
            life_measurement="Recovery at ambient, not in situ. Ask manufacturer for post-test IR.",
        ),
        scope="Steady, 0..75 C film/part envelope conditional on thermal compliance. Test-point sums combine different rated voltages and never rate the board. Conditional rail currents assume unchanged IR. Nominal charge/energy assume constant C and zero initial voltage. No bias, aging, inrush, dynamic, connector or assembly qualification.",
    )


def main():
    p = ArgumentParser()
    p.add_argument("package", type=Path)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    path = args.package
    if path.is_dir():
        path = path / "source.json"
    data = path.read_bytes()
    doc = assess(json.loads(data))
    doc["source_sha256"] = sha256(data).hexdigest()
    raw = (
        json.dumps(doc, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        + "\n"
    )
    if args.out:
        args.out.write_bytes(raw.encode())
    else:
        print(raw, end="")


if __name__ == "__main__":
    main()
