"""In-memory netlist projection only. No replacement routes, geometry or score."""

from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path

import mcu_demand_054 as demand
from header_supply_055 import need, signal_only
from mcu_load_053 import IR_MOHM


def project(src):
    # Keep the original immutable. No old CAM, trace or solver result is valid
    # for a new assignment. The temporary board below models pad roles only.
    d = {
        k: deepcopy(src[k])
        for k in (
            "board",
            "source",
            "schematic",
            "mux",
            "headers",
            "roles",
            "changes",
            "supply_audit",
            "bypass",
        )
    }
    p = d["supply_audit"]
    baseline = demand.reconstruct(d, demand.trusted())[0]
    missing = {
        k.split("/")[1] for k in baseline["output_missing"] if k.startswith("VCC/")
    }
    declared = {
        x
        for case in p["cases"]
        for load in case["conditions"]["loads"]
        for x in load["source"] + load["sink"]
    }
    parts = {r["id"]: r for r in d["board"]["parts"]}
    dropped = []
    q = d["schematic"]
    for port in d["mux"]["selected"]:
        assignments = port["assignments"]
        if set(assignments) not in ({"SCL", "SDA"}, {"TX", "RX"}):
            continue
        interface = port["interface"]
        jack = port["header"]
        h = d["headers"][interface]
        body = parts[jack]
        pins = h["pins"]
        refs = [n for n, k in enumerate(pins, 1) if k == "VCC"]
        if (
            len(refs) != 1
            or pins.count("GND") != 1
            or len(pins) != len(assignments) + 2
        ):
            continue
        n = refs[0]
        pad = jack + "." + str(n)
        if pad not in missing or pad in declared or d["roles"][pad] != "passive":
            continue
        need(
            pad in q["nets"]["VCC"]
            and body["bind"][str(n)] == "VCC"
            and pad not in q["nc"],
            "LOAD",
        )
        q["nets"]["VCC"].remove(pad)
        q["nc"].append(pad)
        pins[n - 1] = ""
        body["bind"].pop(str(n))
        (site,) = [r for r in body["package"]["sites"] if r[0] == str(n)]
        need(site[2] == "passive", "BINDING")
        site[2] = "unused"
        dropped.append(pad)
        d["changes"].append(
            dict(
                id=jack,
                pin=str(n),
                interface=interface,
                purpose="signal_only_header",
                **{"from": "VCC", "to": "NC"},
            )
        )
    need(dropped, "NO_OP")
    p["split"]["signal_only"] = sorted(dropped)
    for key in ("domains", "declared_domains"):
        (bank,) = [k for k in p[key] if k["name"] == "reference"]
        bank["feed"] = [x for x in bank["feed"] if x not in dropped]
    p.pop("demand", None)
    signal_only(d)
    return d


def allowance(data):
    rows = data["rails"]
    cap = {}
    for rail, v in rows.items():
        parts = Counter(
            b["mpn"] for b in v["branches"].values() if b["scope"] == demand.CAP
        )
        voltage = 5.25 if rail == "VIN" else demand.VOUT[1]
        test_ua = sum(count * voltage / IR_MOHM[mpn] for mpn, count in parts.items())
        cap[rail] = dict(
            count=sum(parts.values()), mpn_count=parts, conditional_ua=test_ua
        )
        if v["rated_ma"] is not None:
            slack = v["rated_ma"] - v["bounded_subtotal_ma"]
            cap[rail]["remaining_to_nameplate_ma"] = slack
            cap[rail]["other_terms"] = [
                k
                for k, b in v["branches"].items()
                if b["max_ma"] is None and b["scope"] != demand.CAP
            ]
            cap[rail]["conditional_factor_if_other_terms_zero"] = slack * 1000 / test_ua
            cap[rail]["equal_per_cap_min_ohm_if_other_terms_zero"] = (
                voltage * 1000 * sum(parts.values()) / slack
            )
    return cap


def study(src):
    d = project(src)
    before = demand.reconstruct(src, demand.trusted())[0]
    after = demand.reconstruct(d, demand.trusted())[0]
    required = signal_only(d)
    removed = sorted(set(before["output_missing"]) - set(after["output_missing"]))
    need(
        len(removed) == len(required)
        and not set(after["output_missing"]) - set(before["output_missing"]),
        "DIFF",
    )
    need(
        d["schematic"]["bom"] == src["schematic"]["bom"]
        and d["mux"] == src["mux"]
        and set(d["schematic"]["nets"]) == set(src["schematic"]["nets"])
        and all(
            s == src["schematic"]["nets"][k]
            for k, s in d["schematic"]["nets"].items()
            if k != "VCC"
        ),
        "UNRELATED",
    )
    return dict(
        parent=src["key"],
        names=sorted(required),
        removed=removed,
        before=before["output_missing"],
        after=after["output_missing"],
        upper_ma=after["output_upper_ma"],
        capacitors=allowance(after),
        physical_rebuilt=False,
        qualified=False,
        scope="Netlist projection, not a production package. No inherited copper, voltage, launch or manufacturing result. IR extrapolation is sensitivity only.",
    )


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    result = study(json.loads(args.source.read_bytes()))
    data = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    if args.out:
        args.out.write_text(data + "\n", encoding="utf-8")
    else:
        print(data)
