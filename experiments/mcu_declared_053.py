"""Reconstruct per-case LDO headroom and thermal limits for an MCU package.
No pin coordinates, component references, current values or case counts are assumed.
"""

from argparse import ArgumentParser
from copy import deepcopy
from hashlib import sha256
import json
from math import fsum, isclose, isfinite
from pathlib import Path


def need(ok, why):
    if not ok:
        raise ValueError("declared: " + why)


def num(x):
    need(type(x) in (float, int) and isfinite(x), "non-finite or non-numeric quantity")
    return x


def same(a, b, label):
    need(isclose(num(a), num(b), abs_tol=1e-10, rel_tol=1e-11), label)


def regulators(src):
    # Identify voltage domains by package roles and part identity, not by
    # the first row in an arbitrary ordering of physical currents.
    supply = src["supply_audit"]
    primary = supply["regulator_id"]
    fitted = {k for k, v in src["schematic"]["bom"].items() if v == supply["part"]}
    expected = {primary}
    if split := supply.get("split"):
        need(split["local"] == primary and split["reg"] != primary, "split ownership")
        expected.add(split["reg"])
    need(fitted == expected, "regulator count")
    nets = {pin: net for net, pins in src["schematic"]["nets"].items() for pin in pins}
    need(
        len(nets) == sum(map(len, src["schematic"]["nets"].values())),
        "duplicate terminal",
    )
    ground = src["board"]["ground"]
    rails = {}
    for ref in sorted(fitted):
        (part,) = [p for p in src["board"]["parts"] if p["id"] == ref]
        need(part["mpn"] == supply["part"], "regulator identity")

        def pad(role):
            (number,) = [p[0] for p in part["package"]["sites"] if p[2] == role]
            terminal = f"{ref}.{number}"
            need(nets[terminal] == part["bind"][number], "regulator binding")
            return terminal

        vin, g, out = map(pad, ("power", "ground", "source"))
        need(
            nets[g] == ground and len({nets[vin], nets[g], nets[out]}) == 3,
            "regulator rails",
        )
        rails[ref] = (vin, g, out)
    need(len({nets[o] for _, _, o in rails.values()}) == len(rails), "shorted domains")
    return nets, rails


def envelope(src):
    a = src["supply_audit"]
    cfg = src["regulation"]
    need(cfg == a["regulation"], "substituted specification")
    nominal = num(cfg["rail_v"])
    lim = cfg["limits"]
    need(
        nominal > 0 and num(lim["rated_ma"]) > 0 and num(lim["dropout_max_v"]) >= 0,
        "rating",
    )
    vin_min, vin_max = map(num, lim["input_v"])
    need(0 < vin_min < vin_max, "input window")
    for tol, stored in [
        (cfg["output_tolerance"], a["output_spec_v"]),
        (lim["output_tolerance"], a["source_v"]),
    ]:
        need(0 <= num(tol) < 1, "output tolerance")
        for sign, x in zip((-1, 1), stored, strict=True):
            same(x, nominal * (1 + sign * tol), "output window")
    return a, lim


def declared(src, idx):
    from check_mcu_export_053 import check_answer

    a, lim = envelope(src)
    nets, rails = regulators(src)
    required = idx["execution"]["common"]
    expected = src["physical"]["cases"]
    solved = idx["power"]["cases"]
    need(
        src["key"] == idx["board"]
        and expected == a["cases"]
        and expected
        and len(expected) == len(solved) == len({v["id"] for v in expected}),
        "case identity",
    )
    lo, hi = a["output_spec_v"]
    source_lo, source_hi = a["source_v"]
    vin_lo, vin_hi = lim["input_v"]
    indexed_in = {(v, g): ref for ref, (v, g, o) in rails.items()}
    indexed_out = {(o, g): ref for ref, (v, g, o) in rails.items()}
    rows = []
    for i, (case, raw) in enumerate(zip(expected, solved, strict=True)):
        q = case["conditions"]
        result = raw["solved"]
        reported = raw["regulation"]
        need(
            type(raw["index"]) is int
            and raw["index"] == i
            and raw["status"] == result["status"]
            and result["converged"] is True
            and result["measured"] is result["qualified"] is False,
            "case index/status",
        )
        need(
            num(q["max_drop_fraction"]) == required["dc_path_drop_fraction_max"] > 0
            and num(q["max_rise_c"]) == required["max_temperature_rise_c"] > 0
            and num(q["ambient_c"]) in required["ambient_c"],
            "frozen limits",
        )
        verified = check_answer(dict(case, board=src["board"]), result, src["key"])
        rise = num(result["max_rise_k"])
        need(
            rise >= 0 and all(num(w) >= 0 for w in q["watts"].values()),
            "negative heating",
        )
        same(raw["rise_k"], rise, "summary rise")
        inputs = {}
        outputs = {k: [] for k in rails}
        source = set()
        drop = []
        for load, term in zip(q["loads"], result["terminals"], strict=True):
            origin = tuple(load["source"])
            sink = tuple(load["sink"])
            v0 = num(load["voltage_v"])
            current = num(load["amps"])
            need(
                v0 > 0
                and current >= 0
                and len(origin) == len(sink) == 2
                and nets[origin[0]] == nets[sink[0]] != src["board"]["ground"]
                and nets[origin[1]] == nets[sink[1]] == src["board"]["ground"],
                "physical terminal pair",
            )
            dv = fsum((num(term["feed_mv"]), num(term["return_mv"]))) * 1e-3
            v = v0 - dv
            drop.append(1000 * (v0 * q["max_drop_fraction"] - abs(dv)))
            if sink in indexed_in:
                owner = indexed_in[sink]
                need(
                    owner not in inputs and origin not in indexed_out,
                    "duplicate or cascaded input",
                )
                inputs[owner] = (current, v0, v)
                source.add((origin, v0))
            else:
                need(origin in indexed_out, "foreign output port")
                same(v0, source_lo, "applied low source")
                outputs[indexed_out[origin]].append(
                    (current, v - lo, hi - (source_hi - dv))
                )
        need(
            len(source) == 1
            and inputs.keys() == outputs.keys()
            and all(outputs.values()),
            "unpaired regulator domains",
        )
        _, supply = next(iter(source))
        need(supply in a["input_connector_v"], "supply input")
        iq = num(case["ground_stress_ua"]) * 1e-6
        need(iq >= 0, "ground current")
        domains = []
        for owner, values in outputs.items():
            amps = fsum(z[0] for z in values)
            input_a, vin, delivered = inputs[owner]
            same(input_a, amps + iq, "per-regulator current")
            power = (vin - source_lo) * amps + vin * iq
            same(
                power,
                fsum(q["watts"][pin] for pin in rails[owner]),
                "declared regulator heat",
            )
            domains.append(
                dict(
                    owner=owner,
                    load_a=amps,
                    vin_v=delivered,
                    input_margin_v=min(delivered - vin_lo, vin_hi - delivered),
                    dropout_margin_v=delivered - source_hi - lim["dropout_max_v"],
                    low_margin_v=min(z[1] for z in values),
                    high_margin_v=min(z[2] for z in values),
                    pressure_w=power,
                )
            )
        total = fsum(x["load_a"] for x in domains)
        same(1000 * total, case["load_ma"], "load ledger")
        same(fsum(x["pressure_w"] for x in domains), case["regulator_w"], "heat ledger")
        # Match the native conservative comparison of the combined load
        # against one rating, even if the supply is split.
        rating = lim["rated_ma"] - 1000 * total
        input_margin = min(x["input_margin_v"] for x in domains)
        headroom = min(x["dropout_margin_v"] for x in domains)
        output = min(min(x["low_margin_v"], x["high_margin_v"]) for x in domains)
        heat = q["max_rise_c"] - rise
        same(reported["load_a"], total, "regulator total")
        same(reported["dropout_margin_v"], headroom, "dropout")
        same(reported["rail_margin_v"], output, "output")
        bad_power = min(drop) < 0 or min(rating, input_margin, headroom, output) < 0
        bad_heat = heat < 0
        ok = not (bad_power or bad_heat)
        need(reported["ok"] is ok, "regulation verdict")
        rows.append(
            dict(
                id=case["id"],
                index=i,
                domains=domains,
                load_a=total,
                capacity_margin_ma=rating,
                drop_margin_mv=min(drop),
                input_margin_v=input_margin,
                dropout_margin_v=headroom,
                rail_margin_v=output,
                thermal_margin_k=heat,
                copper_w=verified["copper_w"],
                m04_negative=bad_power,
                m05_negative=bad_heat,
                ok=ok,
            )
        )
    ok = all(v["ok"] for v in rows)
    need(idx["power"]["ok"] is ok, "aggregate verdict")
    return dict(
        cases=rows,
        ok=ok,
        m04_negative=any(v["m04_negative"] for v in rows),
        m05_negative=any(v["m05_negative"] for v in rows),
        minima={
            k: min(v[k] for v in rows)
            for k in (
                "capacity_margin_ma",
                "drop_margin_mv",
                "input_margin_v",
                "dropout_margin_v",
                "rail_margin_v",
                "thermal_margin_k",
            )
        },
        qualified=False,
        measured=False,
        scope="Declared DC and thermal conditions only. Fixed current translation, combined regulation capacity screen. No operating envelope or junction qualification.",
    )


def mutations(src, idx):
    """Corrupt one field at a time in memory, without changing the package."""
    expected = declared(src, idx)
    damaged = []
    for label in (
        "missing_case",
        "wrong_index",
        "low_voltage",
        "current",
        "headroom",
        "drop",
        "foreign_port",
        "rise",
        "wrong_status",
        "verdict",
        "aggregate",
        "unbalanced",
    ):
        bad = deepcopy(idx["power"])
        row = bad["cases"][0]
        result = row["solved"]
        reg = row["regulation"]
        term = result["terminals"][0]
        if label == "missing_case":
            bad["cases"].pop()
        elif label == "wrong_index":
            row["index"] += 1
        elif label == "low_voltage":
            reg["rail_margin_v"] -= 0.001
        elif label == "current":
            reg["load_a"] += 0.001
        elif label == "headroom":
            reg["dropout_margin_v"] += 0.001
        elif label == "drop":
            term["drop_margin_mv"] -= 1
        elif label == "foreign_port":
            term["sink"].reverse()
        elif label == "rise":
            row["rise_k"] += 1
        elif label == "wrong_status":
            row["status"] = "foreign"
        elif label == "verdict":
            reg["ok"] = not reg["ok"]
        elif label == "aggregate":
            bad["ok"] = not bad["ok"]
        elif label == "unbalanced":
            result["balance_w"] = 1
        try:
            declared(src, dict(idx, power=bad))
        except ValueError:
            damaged.append(label)
            continue
        raise ValueError("accepted corrupt case " + label)
    need(declared(src, idx) == expected, "mutated source")
    return damaged


def classify_controls(src, idx):
    """Unit tests for the distinction between a valid failure and stale data.
    Synthetic answers never enter the evidence for the physical board.
    """
    v = declared(src, idx)
    need(v["ok"], "classification control needs a clean declared baseline")
    cases = src["physical"]["cases"]
    case = cases[0]
    q = case["conditions"]
    output = src["supply_audit"]["output_spec_v"][0]
    supplies = regulators(src)[1]
    positives = {(p, g) for _, g, p in supplies.values()}
    for kind in ("m04_negative", "m05_negative"):
        power = deepcopy(idx["power"])
        power["ok"] = False
        row = power["cases"][0]
        result = row["solved"]
        row["regulation"]["ok"] = False
        if kind == "m04_negative":
            j = next(
                i for i, v in enumerate(q["loads"]) if tuple(v["source"]) in positives
            )
            line = q["loads"][j]
            term = result["terminals"][j]
            drop = line["voltage_v"] - output + 0.001
            need(
                0 < drop < line["voltage_v"] * q["max_drop_fraction"],
                "isolate voltage from IR limit",
            )
            term["feed_mv"] = 1000 * drop - term["return_mv"]
            term["actual_v"] = line["voltage_v"] - drop
            term["drop_margin_mv"] = 1000 * (
                line["voltage_v"] * q["max_drop_fraction"] - drop
            )
            result["copper_w"] = fsum(
                (t["feed_mv"] + t["return_mv"]) * 1e-3 * load["amps"]
                for t, load in zip(result["terminals"], q["loads"], strict=True)
            )
            row["regulation"]["rail_margin_v"] = term["actual_v"] - output
        else:
            row["status"] = result["status"] = "limit_exceeded"
            result["ok"] = False
            row["rise_k"] = result["max_rise_k"] = q["max_rise_c"] + 1
            result["hotspot"][2] = q["ambient_c"] + row["rise_k"]
            result["thermal_margin_k"] = -1
        answer = declared(src, dict(idx, power=power))
        need(
            answer[kind]
            and not answer["ok"]
            and answer["m04_negative"] != answer["m05_negative"]
            and answer["cases"][0][kind],
            "misclassified " + kind,
        )
    return ["m04_only", "m05_only"]


def main():
    from clock_feedback_053 import packet

    p = ArgumentParser(description=__doc__)
    p.add_argument("--package", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--mutate", action="store_true")
    args = p.parse_args()
    source, inputs = packet(args.package)
    raw = (args.package / "receipt.json").read_bytes()
    need(sha256(raw).hexdigest() == inputs["receipt_sha256"], "receipt changed")
    receipt = json.loads(raw)
    report = declared(source, receipt)
    if args.mutate:
        report["rejected"] = mutations(source, receipt)
        if report["ok"]:
            report["synthetic_classification_checks"] = classify_controls(
                source, receipt
            )
    report["inputs"] = inputs
    with args.out.open("x", encoding="utf8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")
    print(
        inputs["revision"],
        len(report["cases"]),
        report["m04_negative"],
        report["m05_negative"],
    )


if __name__ == "__main__":
    main()
