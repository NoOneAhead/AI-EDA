"""Independent terminal, passive and copper checks for split-domain controllers."""

from collections import Counter
from copy import deepcopy
from pathlib import Path
import argparse
import json
from types import SimpleNamespace

import mcu_erc_052 as legacy
import mcu_fab_053 as card
from mcu_fab_052 import check, read, sha
from mcu_fab_053 import MCU

SCOPE = (
    "DS9826 Rev 6 Fig 13. Two VDD, dedicated VDDIO2, VDDA. The extra 100 nF is "
    "assigned to VDD_2. Count capacitors, not just distinct pad and value pairs. "
    "Top path and ground access are geometric checks only."
)


def boot_mode():
    return {"BOOT0": "System memory requires nBOOT1=1. No option state inferred."}


def ratings():
    return dict(
        source="DS9826 Rev 6 T21-25. Absolute maxima are not operating points.",
        flash_kib=64,
        sram_kib=16,
        core_bits=32,
        vdd_v=[2, 3.6],
        vbat_v=[1.65, 3.6],
        vddio2_v=[1.65, 3.6],
        vdda_v=["VDD", 3.6],
        pad_spread_abs_max_mv=50,
        ivdd_ivss_absolute_ma=120,
        io_absolute_ma=25,
        io_total_absolute_ma=80,
        io2_source_absolute_ma=40,
        package_power_mw_at_85c=370,
        temp_c=[-40, 85],
        requires="Terminal VDDA >= VDD, VDDIO2 sequence, PVT and application current review.",
    )


def bypass_limits(d):
    bom = d["schematic"]["bom"]
    limits = Counter()
    for ref, m in bom.items():
        if m == MCU:
            rows = {9: [0.01, 1.0], 24: [0.1], 36: [0.1, 4.7], 48: [0.1, 0.1, 4.7]}
        elif m in (card.oracle.LDO, "TPS7A2033PDBVR"):
            rows = {1: [4.7], 5: [4.7]}
        else:
            continue
        for pin, values in rows.items():
            for value in values:
                limits[(f"{ref}.{pin}", value, 3000, 4000)] += 1
    return limits


def evaluate(d):
    profile = SimpleNamespace(
        MCU=MCU,
        package_frame=card.package_frame,
        BOOT_OHM=card.BOOT_OHM,
        lands=card.lands,
        family_contract=card.family_contract,
        boot_mode=boot_mode,
        ratings=ratings,
        bypass_limits=bypass_limits,
        SCOPE=SCOPE,
    )
    logic, pos, actual = legacy.pins(d, profile)
    logic["centerline_connectivity"] = legacy.topology(d, pos, actual)
    detail = legacy.ratings(d, actual, profile)
    check(set(detail["parts"]) == d["schematic"]["bom"].keys(), "E_RATING_COVERAGE")
    unresolved = [
        dict(reference=k, mpn=v["mpn"], requires=v["conditions"]["requires"])
        for k, v in detail["parts"].items()
        if v["conditions"].get("requires")
    ]
    sources = dict(
        legacy.SOURCES,
        MCU="https://www.st.com/resource/en/datasheet/stm32f072c8.pdf",
        RM="RM0091 Rev10 T3",
        ES=None,
    )
    return dict(
        key=d["key"],
        m02=dict(erc=True, network=logic, ratings=detail, unresolved=unresolved),
        m14=legacy.bypass(d, pos, actual, profile),
        contacts=card.boot_reference(d),
        measured=False,
        production=False,
        qualified=False,
        sources=sources,
    )


def mutants(d):
    rejected = {}

    def challenge(name, edit):
        v = deepcopy(d)
        edit(v)
        try:
            r = evaluate(v)
        except (ValueError, AssertionError) as err:
            rejected[name] = str(err)[:180]
        else:
            check(r["m14"]["status"] == "FAIL", "E_FALSE_ACCEPT", name)
            rejected[name] = "E_BYPASS_LIMIT"

    def chip(v):
        return next(p for p in v["board"]["parts"] if p["mpn"] == MCU)

    def paired(v):
        ids = {p["id"] for p in v["board"]["parts"] if p["mpn"] == card.oracle.HF}
        return [
            link
            for link in v["bypass"]
            if link[1].endswith(".48") and link[0].split(".")[0] in ids
        ]

    def duplicate(v):
        a, b = paired(v)
        a[0] = b[0]

    check(len(paired(d)) == 2, "E_DUPLICATE_REQUIREMENT")
    challenge("shared_capacitor", duplicate)
    challenge("missing_second", lambda v: v["bypass"].remove(paired(v)[1]))
    challenge("widened_policy", lambda v: paired(v)[0].__setitem__(3, 5000))
    challenge(
        "foreign_rail", lambda v: paired(v)[0].__setitem__(1, chip(v)["id"] + ".36")
    )
    challenge(
        "io2_role", lambda v: chip(v)["package"]["sites"][35].__setitem__(2, "output")
    )
    challenge("analog_ground", lambda v: chip(v)["bind"].__setitem__("8", "VCC"))
    challenge("false_nc", lambda v: chip(v)["bind"].__setitem__("20", "BOOT1"))
    challenge(
        "loadout",
        lambda v: v["schematic"]["bom"].__setitem__(chip(v)["id"], card.oracle.F103),
    )
    challenge("missing_run", lambda v: v["routes"].pop())
    return rejected


def audit(package, mutate=True):
    idx = read((package / "receipt.json").read_bytes())
    raw = (package / "design.json").read_bytes()
    d = read(raw)
    check(
        idx["board"] == d["key"] and idx["entries"]["design.json"] == sha(raw),
        "E_RECEIPT",
    )
    for name, h in idx["entries"].items():
        p = (package / name).resolve()
        check(
            p.is_relative_to(package.resolve()) and sha(p.read_bytes()) == h,
            "E_SEAL",
            name,
        )
    out = evaluate(d)
    out.update(
        revision=idx["revision"], receipt=sha((package / "receipt.json").read_bytes())
    )
    if mutate:
        out["rejected"] = mutants(d)
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.package)
    with args.out.open("x", encoding="utf8") as f:
        json.dump(result, f, ensure_ascii=False, allow_nan=False, indent=2)
    print(result["revision"], result["m14"]["status"], len(result["rejected"]))
