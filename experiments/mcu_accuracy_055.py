"""Rebuild pre-routing regulator requirements from the BOM and actual terminals.
Only a reviewed, pinned library may introduce a joint operating guarantee.
"""

from hashlib import sha256
import json
from pathlib import Path
import re

from mcu_demand_054 import finite, need, same


def pair(value):
    need(
        isinstance(value, list)
        and len(value) == 2
        and all(map(finite, value))
        and value[0] <= value[1],
        "ordered range",
    )
    return value


def contains(outer, inner):
    a, b = pair(outer)
    x, y = pair(inner)
    return a <= x <= y <= b


def digest(text):
    return (
        isinstance(text, str)
        and re.fullmatch("[a-f0-9]{64}", text) is not None
        and text != "0" * 64
    )


def citation(record, grade):
    return (
        record["grade"] == grade
        and isinstance(record["locator"], str)
        and bool(record["locator"].strip())
        and isinstance(record["source"], str)
        and record["source"].startswith("https://")
        and len(record["source"]) > 8
        and digest(record["source_sha256"])
    )


def pinned(path):
    raw = path.read_bytes()
    need(
        sha256(raw).hexdigest() == path.with_suffix(".sha256").read_text().strip(),
        "review checksum",
    )
    return json.loads(raw)


def ratings(audit=None):
    book = pinned(Path(__file__).resolve().parents[1] / "library/mcu_supply/parts.json")
    need(book["schema"] == "MCUSupplyParts/1", "rating book")
    if audit is not None:
        part = audit["part"]
        entry = book["parts"][part]
        same(entry["limits"], audit["regulation"]["limits"], "regulator catalog")
        same(
            entry["parameters"]["output_v"],
            audit["regulation"]["rail_v"],
            "nominal output",
        )
        same(entry["source"], audit["source"]["regulator"], "regulator source")
        same(
            book["interfaces"]["regulation"][part],
            audit["source"]["conditions"],
            "regulator conditions",
        )
    return book["interfaces"].get("rail_accuracy", {})


def assess_grade(req, row):
    # Missing or inapplicable evidence is an unresolved condition. A claimed
    # qualification in the serialized source is still checked separately.
    try:
        g = row["joint"]
        app = row["application"]
        lim = req["limits"]
        load = pair(req["load_ma"])
        en = pair(g["enable_v"])
        line = pair(g["input_v"])
        low, high = pair(g["en_minus_in_v"])
        v0, v1 = pair(g["output_v"])
        cin = pair(app["local_cin_uf"])
        local = pair(app["local_cout_uf"])
        total = pair(app["total_cout_uf"])
        esr = pair(app["esr_mohm"])
        return all(
            (
                citation(row, "joint_operating_accuracy"),
                citation(app, "biased_aged_network_with_external_loads"),
                row["mpn"] == req["mpn"],
                row["rail"] == req["rail"],
                req["ties"] is True,
                req["rated_load"] is True,
                finite(req["input_upper_ma"]) and req["input_upper_ma"] > 0,
                app["capacitors"] == req["capacitors"],
                0 < load[0] <= load[1] <= lim["rated_ma"],
                contains(lim["tolerance_load_ma"], load),
                contains(g["load_ma"], load),
                contains(g["junction_c"], lim["junction_c"]),
                contains(line, req["connector_v"]),
                contains(en, req["connector_v"]),
                low < 0 < high,
                contains(lim["tolerance_input_v"], line),
                contains(lim["input_v"], en),
                en[0] >= lim["logic_high_min_v"],
                line[0] >= v1 + lim["dropout_max_v"],
                0 < v0 < v1,
                contains(req["source_v"], [v0, v1]),
                contains(req["output_spec_v"], req["source_v"]),
                contains(app["input_v"], line),
                contains(app["output_v"], req["output_spec_v"]),
                contains(app["temperature_c"], req["ambient_to_film_c"]),
                cin[0] >= lim["c_in_effective_recommended_min_uf"],
                contains(lim["c_out_effective_uf"], local),
                contains(lim["c_out_effective_uf"], total),
                all(a <= b for a, b in zip(local, total, strict=True)),
                esr[0] >= 0 and 0 < esr[1] <= lim["c_out_esr_max_mohm"],
                contains(g["cin_uf"], cin),
                contains(g["cout_uf"], total),
                contains(g["esr_mohm"], esr),
            )
        )
    except (KeyError, TypeError, ValueError, IndexError):
        return False


def reconstruct(d, reviewed):
    p = d["supply_audit"]
    q = d["schematic"]
    bom = q["bom"]
    pins = {pad: net for net, group in q["nets"].items() for pad in group}
    need(len(pins) == sum(map(len, q["nets"].values())), "terminal alias")
    attached = {}
    for pad, lead, *_ in d["bypass"]:
        net = pins[pad]
        owner = pad.split(".")[0]
        need(
            pad not in attached and pins[lead] == net and pins[owner + ".2"] == "GND",
            "capacitor ownership",
        )
        attached[pad] = [net, bom[owner], lead]
    rails = {}
    cold, warm = d["source"]["ambient_c"]
    request = p["demand"]
    for rail, ident in (("VCC", p["regulator_id"]), ("VEXT", p["split"]["reg"])):
        expected = {"1": "VIN", "2": "GND", "3": "VIN", "5": rail}
        actual = {
            k.split(".")[1]: v for k, v in pins.items() if k.split(".")[0] == ident
        }
        caps = {
            pad: details
            for pad, details in attached.items()
            if details[0] in ("VIN", rail)
        }
        need(
            all(
                sum(z[2] == ident + suffix for z in caps.values()) == 1
                for suffix in (".1", ".5")
            ),
            "local bypass",
        )
        need(
            set(caps)
            == {
                key
                for net in ("VIN", rail)
                for key, b in request["rails"][net]["branches"].items()
                if b["scope"] == "dielectric_dc_leakage"
            },
            "rail capacitor set",
        )
        req = dict(
            rail=rail,
            mpn=bom[ident],
            id=ident,
            ties=actual == expected,
            capacitors=caps,
            ambient_to_film_c=[cold, warm + d["source"]["max_rise_c"]],
            connector_v=p["input_connector_v"],
            source_v=p["source_v"],
            output_spec_v=p["output_spec_v"],
            limits=p["regulation"]["limits"],
            rated_load=request["rated_for_operation"],
            input_upper_ma=request["input_upper_ma"],
            load_ma=[p["preload"]["min_ma"], request["rails"][rail]["upper_ma"]],
        )
        basis = reviewed.get(bom[ident], {}).get(rail)
        good = assess_grade(req, basis)
        rails[rail] = dict(required=req, accepted=good, basis=basis if good else None)
    joint = all(r["accepted"] for r in rails.values())
    return dict(schema="RailRating/1", rails=rails), True if joint else None


def verify(d):
    # Call after mcu_demand_054.verify. Historical records never acquire a
    # proof retroactively, even if a later book includes a new row.
    p = d["supply_audit"]
    if "accuracy" not in p:
        need(p["checks"]["full_rating_accuracy"] is None, "legacy rating evidence")
        return False
    report, expected = reconstruct(d, ratings(p))
    same(report, p["accuracy"], "independent regulator conditions")
    need(p["checks"]["full_rating_accuracy"] is expected, "unjustified output accuracy")
    return expected is True
