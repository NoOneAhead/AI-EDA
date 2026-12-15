"""Offline replay of a RailDemand/1 ledger for separate IO and two LDOs.

Authority is a reviewed repository library, never application JSON. Historical
sources without a ledger can be projected with --project, never certified.
"""

import argparse
import json
import math
from pathlib import Path
import re

MCU = "all_active_modes_crystal_io_drive_internal_pulls_vbat"
TAP = "reference_port_nonnegative_signals_no_backdrive"
CAP = "dielectric_dc_leakage"
LDO = "ground_plus_enable_all_loads"

DESCRIPTION = (
    "Static current at requested rail potentials, nonnegative signals, no backdrive. "
    "Initial resistor tolerance and film temperature only. Transfer each output once to VIN. "
    "Pressure, startup, thermal and DC accuracy remain separate."
)
VOUT = (3.3 * 0.97, 3.3 * 1.03)
VIN = (4.75, 5.25)
TEMP = (0, 75)
F0 = "STM32F072C8T6"
REG = "TPS7A2033PDBVR"
CAPACITORS = {
    "C2012X7R1E475K125AB",
    "C2012X7R2A104K125AA",
    "C2012X7R1E105K125AB",
    "C1005X7R1H103K050BB",
}
PRESSURE_IGND_EN = 2.00025
EXTERNAL = 80.0


def need(test, reason):
    if not test:
        raise ValueError(reason)


def finite(n):
    return type(n) in (int, float) and math.isfinite(n)


def same(expected, actual, name="demand"):
    if isinstance(expected, dict):
        need(isinstance(actual, dict) and actual.keys() == expected.keys(), name)
        for k in expected:
            same(expected[k], actual[k], name + "." + k)
    elif isinstance(expected, list):
        need(isinstance(actual, list) and len(actual) == len(expected), name)
        for e, a in zip(expected, actual, strict=True):
            same(e, a, name)
    elif finite(expected):
        need(
            finite(actual)
            and math.isclose(expected, actual, abs_tol=1e-10, rel_tol=1e-12),
            name,
        )
    else:
        need(type(actual) is type(expected) and actual == expected, name)


def trusted():
    # No arbitrary authority path supplied by the request or working directory.
    from hashlib import sha256

    path = Path(__file__).resolve().parents[1] / "library/mcu_supply/parts.json"
    data = path.read_bytes()
    need(
        sha256(data).hexdigest() == path.with_suffix(".sha256").read_text().strip(),
        "supply book digest",
    )
    book = json.loads(data)
    need(book["schema"] == "MCUSupplyParts/1", "supply book")
    return book["interfaces"].get("operating_limits", {})


def applicable(row, kind, mpn, voltage, temp):
    def covers(key, interval):
        data = row.get(key)
        return (
            isinstance(data, list)
            and len(data) == 2
            and all(map(finite, data))
            and data[0] <= interval[0] <= interval[1] <= data[1]
        )

    if not isinstance(row, dict):
        return False
    ma = row.get("max_ma")
    sha = row.get("source_sha256")
    grade = "application_limit" if kind == TAP else "operating_max"
    return bool(
        row.get("grade") == grade
        and row.get("scope") == kind
        and row.get("mpn") == mpn
        and finite(ma)
        and (ma > 0 or ma == 0 and kind == TAP)
        and isinstance(sha, str)
        and sha != "0" * 64
        and re.fullmatch("[a-f0-9]{64}", sha)
        and isinstance(row.get("source"), str)
        and row["source"].startswith("https://")
        and isinstance(row.get("locator"), str)
        and row["locator"].strip()
        and covers("voltage_v", voltage)
        and covers("temperature_c", temp)
    )


def resistance(mpn):
    code = re.fullmatch(r"CRCW0805([0-9]{1,3})([RK])([0-9]{0,2})FKEA", mpn)
    need(code and len(code[1] + code[3]) == 3, "unverified resistance")
    nominal = float(code[1] + "." + code[3]) * (1000 if code[2] == "K" else 1)
    need(nominal > 0, "resistance sign")
    return [nominal * (1 + sign * 0.01) * (1 + sign * 55e-4) for sign in (-1, 1)]


def matches_port(pin, pad, row):
    ref, feed = pad.split(".")
    wires = {p.split(".")[1]: v for p, v in pin.items() if p.split(".")[0] == ref}
    options = row.get("interfaces")
    return isinstance(options, list) and {"feed": feed, "connections": wires} in options


def reconstruct(src, reviewed):
    p = src["supply_audit"]
    bom = src["schematic"]["bom"]
    nets = src["schematic"]["nets"]
    pin = {pad: k for k, pads in nets.items() for pad in pads}
    need(len(pin) == sum(map(len, nets.values())), "duplicate terminal")
    ctrl = src["mux"]["controller"]
    main = p["regulator_id"]
    split = p["split"]
    aux = split["reg"]
    head = src["headers"]["supply"]["id"]
    ext = head + ".3"
    need(
        main != aux and bom[main] == bom[aux] == REG and bom[ctrl] == F0, "supply grade"
    )
    need(
        [head + ".3", head + ".4"] == split["port"]
        and pin[head + ".1"] == "VIN"
        and pin[ext] == "VEXT"
        and pin[head + ".2"] == pin[head + ".4"] == "GND",
        "external load",
    )
    need(
        p["regulation"]["limits"]["rated_ma"] == 300
        and p["current"]["external_ma"] == EXTERNAL
        and src["source"]["ambient_c"] == [0, 45]
        and src["source"]["max_rise_c"] == 30,
        "unsupported request",
    )
    same(list(VOUT), p["output_spec_v"], "rail")
    same(list(VIN), p["input_connector_v"], "input")
    for unit, net in ((main, "VCC"), (aux, "VEXT")):
        need(
            [pin[unit + "." + n] for n in ("1", "2", "3", "5")]
            == ["VIN", "GND", "VIN", net],
            "LDO wiring",
        )
    ctrl_pads = sorted(f"{ctrl}.{n}" for n in (1, 9, 24, 36, 48))
    need(all(pin[k] == "VCC" for k in ctrl_pads), "MCU supply including backup")
    need(all(pin[f"{ctrl}.{n}"] == "GND" for n in (8, 23, 35, 47)), "MCU return")
    references = {
        f"{h['id']}.{n}"
        for h in src["headers"].values()
        for n, v in enumerate(h["pins"], 1)
        if v == "VCC"
    }
    need(references and all(pin[k] == "VCC" for k in references), "reference ports")
    boot = next(row for row in p["contacts"]["legs"] if row["net"] == "BOOT0")
    need(
        pin[boot["common"]] == "VCC"
        and bom[boot["switch"]] == "B3U-1000P"
        and set(nets["BOOT0_SW"]) == {boot["contact"], boot["series"] + ".1"}
        and pin[boot["series"] + ".2"] == "BOOT0",
        "series path",
    )
    # Independently budget historical stress, never used as an operating bound.
    preload = VOUT[1] * 1000 / resistance(bom[split["preload"]])[0]
    pulls = 3 * VOUT[1] * 1000 / resistance("CRCW08051K80FKEA")[0]
    div = p["contacts"]["boot_divider"]
    buttons = (
        (VOUT[1] + 0.05) * (1000 / resistance("CRCW08052K20FKEA")[0] + 1 / 25)
        + 0.001
        + div["switch_ma"][1]
        + div["top_closed_ma"][1]
    )
    pressures = {"VCC": 120 + preload + pulls + buttons, "VEXT": EXTERNAL + preload}
    pressures["VIN"] = sum(pressures.values()) + 2 * PRESSURE_IGND_EN
    rails = {}
    missing = []
    for net, source in (
        ("VCC", main + ".5"),
        ("VEXT", aux + ".5"),
        ("VIN", head + ".1"),
    ):
        branches = {}
        pending = set(nets[net]) - {source}

        def add(pads, scope, mpn, ma=None, evidence=None, temperature=TEMP):
            if ma is None and scope not in ("unclassified", "output_transfer"):
                row = reviewed.get(scope, {}).get(mpn)
                if applicable(
                    row, scope, mpn, VIN if net == "VIN" else VOUT, temperature
                ) and (scope != TAP or matches_port(pin, pads[0], row)):
                    ma = row["max_ma"]
                    evidence = row
            label = "+".join(pads)
            need(label not in branches, "duplicate branch")
            branches[label] = dict(scope=scope, mpn=mpn, max_ma=ma, evidence=evidence)
            if scope != "output_transfer":
                need(set(pads) <= pending, "unmatched positive terminal")
                pending.difference_update(pads)

        if net == "VCC":
            add(ctrl_pads, MCU, F0, temperature=(-40, 105))
            for tap in sorted(references):
                add([tap], TAP, bom[tap.split(".")[0]])
        elif net == "VEXT":
            add([ext], "external_request", bom[head], EXTERNAL)
        else:
            for unit in (main, aux):
                add([unit + ".1", unit + ".3"], LDO, REG, temperature=(-40, 125))
            for rail in ("VCC", "VEXT"):
                add([rail], "output_transfer", REG, rails[rail]["upper_ma"])
        for pad in sorted(pending):
            ref, n = pad.split(".")
            part = bom[ref]
            if part in CAPACITORS:
                need(n == "1" and pin[ref + ".2"] == "GND", "shunt capacitor")
                add([pad], CAP, part)
            elif (
                net != "VIN"
                and n == "1"
                and (part.startswith("CRCW") or pad == boot["common"])
            ):
                r = boot["series"] if pad == boot["common"] else ref
                interval = resistance(bom[r])
                add(
                    [pad],
                    "series_resistance",
                    bom[r],
                    1000 * VOUT[1] / interval[0],
                    dict(id=r, ohm=interval),
                )
            else:
                add([pad], "unclassified", part)
        need(not pending, "unassigned rail pins")
        lack = sorted(k for k, r in branches.items() if r["max_ma"] is None)
        subtotal = math.fsum(
            r["max_ma"] for r in branches.values() if r["max_ma"] is not None
        )
        max_ma = None if lack else subtotal
        rated = None if net == "VIN" else 300
        if rated:
            missing.extend(net + "/" + k for k in lack)
        pressure = pressures[net]
        same(
            pressure,
            1000 * sum(r["current_a"] for r in p["domains"] if r["net"] == net),
            "pressure " + net,
        )
        rails[net] = dict(
            branches=branches,
            missing=lack,
            bounded_subtotal_ma=subtotal,
            upper_ma=max_ma,
            pressure_ma=pressure,
            rated_ma=rated,
            pressure_reserve_ma=None if rated is None else rated - pressure,
            operating_reserve_ma=None
            if rated is None or max_ma is None
            else rated - max_ma,
        )
    outputs = [rails[k] for k in ("VCC", "VEXT")]
    combined = None if missing else sum(o["upper_ma"] for o in outputs)
    actual = all(
        (
            o["operating_reserve_ma"]
            if o["upper_ma"] is not None
            else o["pressure_reserve_ma"]
        )
        >= 0
        for o in outputs
    )
    report = dict(
        schema="RailDemand/1",
        rails=rails,
        output_missing=sorted(missing),
        output_upper_ma=combined,
        input_upper_ma=rails["VIN"]["upper_ma"],
        rated_for_operation=None if missing else actual,
        scope=DESCRIPTION,
    )
    return report, actual, rails["VCC"]["branches"]["+".join(ctrl_pads)]["max_ma"]


def verify(src):
    from header_supply_055 import signal_only

    signal_only(src)
    expected, rated, controller = reconstruct(src, trusted())
    p = src["supply_audit"]
    same(expected, p.get("demand"))
    same(controller, p["supply_groups"]["actual_operating_upper_ma"], "MCU")
    same(rated, p["checks"]["regulator_capacity"], "rail capacity")
    same(
        expected["output_upper_ma"],
        p["checks"]["actual_active_upper_ma"],
        "combined output",
    )
    return expected


if __name__ == "__main__":
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("source", type=Path)
    arg.add_argument("--project", action="store_true")
    arg.add_argument("--out", type=Path)
    opts = arg.parse_args()
    src = json.loads(opts.source.read_bytes())
    if opts.project:
        need("demand" not in src["supply_audit"], "verify existing ledger instead")
        result = {
            "historical_projection_only": True,
            "demand": reconstruct(src, trusted())[0],
        }
    else:
        result = {"verified_ledger": True, "demand": verify(src)}
    data = json.dumps(result, sort_keys=True, indent=2, allow_nan=False)
    if opts.out:
        opts.out.write_text(data + "\n", encoding="utf-8")
    else:
        print(data)
