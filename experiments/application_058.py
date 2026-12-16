"""Per-pin application envelope. Evidence files are external to the generated board."""

from fractions import Fraction as Q
from hashlib import sha256
import json
from pathlib import Path
from common_024 import read, sha
from mcu_accuracy_055 import contains, digest, finite, need, pair
from mcu_matrix_055 import fingerprint
from mcu_erc_053 import ratings
from m20_contact_055 import PARTS, limits

# Reviewed manifests must be pinned by the reviewer in this module. Generated
# diagnostics, schema names, archive filenames and untrusted flags cannot grant
# a rating. No current public package has independent joint application data.
REVIEWED = {}
REVIEW_DIR = Path(__file__).resolve().parent / "application_review"


def archive(binding):
    token = REVIEWED.get(fingerprint(binding))
    if token is None:
        return {}
    need(digest(token), "review pin")

    def unique(items):
        fields = dict(items)
        need(len(fields) == len(items), "duplicate review field")
        return fields

    def load(name):
        need(digest(name), "archive name")
        raw = (REVIEW_DIR / (name + ".json")).read_bytes()
        need(sha256(raw).hexdigest() == name, "archive content")
        return json.loads(raw, object_pairs_hook=unique)

    manifest = load(token)
    need(
        manifest["schema"] == "FittedApplication/1"
        and fingerprint(manifest["binding"]) == fingerprint(binding),
        "archive binding",
    )
    records = {}
    for ref, key in manifest["components"].items():
        doc = load(key)
        need(
            doc["subject"] == fingerprint(binding)
            and doc["reference"] == ref
            and doc["grade"] == "reviewed_joint_operating_envelope"
            and type(doc["locator"]) is str
            and bool(doc["locator"].strip())
            and digest(doc["basis_sha256"]),
            "review scope",
        )
        raw = (REVIEW_DIR / (doc["basis_sha256"] + ".evidence")).read_bytes()
        need(
            len(raw) > 0 and sha256(raw).hexdigest() == doc["basis_sha256"],
            "basis content",
        )
        records[ref] = dict(doc["ratings"], review_sha256=key)
    return records


def interface_pins(s, physical, mcu):
    # A reviewed archive cannot select a smaller signal set than the multiplexer.
    active = {ref: set() for ref in physical if ref != mcu}
    pads = set()
    used = set()
    for selected in s["mux"]["selected"]:
        ref = selected["header"]
        mapping = selected["assignments"]
        need(ref in active and ref not in used and mapping, "interface scope")
        used.add(ref)
        for line in mapping.values():
            pin = str(line["header_pin"])
            pad = str(line["pad"])
            net = line["net"]
            need(
                net
                and pin not in active[ref]
                and pad not in pads
                and physical[ref].get(pin) == net == physical[mcu].get(pad),
                "interface mapping",
            )
            active[ref].add(pin)
            pads.add(pad)
    local = {
        leg["net"]
        for leg in s["supply_audit"]["contacts"]["legs"]
        if leg["switch"] in s["schematic"]["bom"]
        and leg["contact"] in s["schematic"]["nets"].get(leg["leg"], [])
    }
    # Other exposed control legs need a joined model. In particular, the
    # switched baseline does not establish a current split for an external strap.
    return active, local, pads


def context(pkg, erc, rules):
    s = read(pkg / "source.json")
    receipt = read(pkg / "receipt.json")
    need(
        receipt["entries"]["source.json"] == sha(pkg / "source.json")
        and receipt["board"] == s["key"],
        "source binding",
    )
    p = s["supply_audit"]
    bom = s["schematic"]["bom"]
    parts = erc["ratings"]["parts"]
    need({k: v["mpn"] for k, v in parts.items()} == bom, "rated BOM")
    m = s["mux"]["controller"]
    chip = p["source"]["controller"]
    need(
        chip["mpn"] == bom[m] and parts[m]["conditions"] == ratings(),
        "controller rating identity",
    )
    pins = {r["id"]: r["bind"] for r in s["board"]["parts"]}
    nc = set(s["schematic"]["nc"])
    physical = {}
    for ref, part in parts.items():
        card = part["conditions"]
        if "requires" not in card:
            continue
        n = 48 if m == ref else PARTS[part["mpn"]]
        pinset = {str(i): pins[ref].get(str(i)) for i in range(1, n + 1)}
        for pin, net in pinset.items():
            tag = ref + "." + pin
            need(
                (net is None) == (tag in nc)
                and (net is None or tag in s["schematic"]["nets"][net]),
                "unaccounted pin",
            )
        need(set(pins[ref]) <= pinset.keys(), "pin outside package")
        if ref != m:
            card0 = limits(part["mpn"])
            need(all(card[k] == v for k, v in card0.items()), "header limits")
            need(
                len(s["header_design"]["mating"][ref]) == n
                and {v["pin"]: v["net"] for v in s["header_design"]["mating"][ref]}
                == pinset,
                "header contacts",
            )
        physical[ref] = pinset
    need(
        m in physical and set(s["header_design"]["mating"]) == set(physical) - {m},
        "application scope",
    )
    need(
        all(
            physical[m][str(pin)] == ("GND" if role.startswith("VSS") else "VCC")
            for role, pin in chip["pins"].items()
        ),
        "supply identities",
    )
    binding = dict(
        revision=receipt["revision"],
        receipt=sha(pkg / "receipt.json"),
        source=sha(pkg / "source.json"),
        rules=fingerprint(rules),
        bom=fingerprint(bom),
        pins=fingerprint(physical),
        routes=fingerprint(s["routes"]),
        electrical=fingerprint(erc),
        operating_program=fingerprint(p),
    )
    a, b = pair(rules["ambient_c"])
    rise = rules["max_temperature_rise_c"]
    need(finite(rise) and rise >= 0, "temperature")
    active, local, pads = interface_pins(s, physical, m)
    return dict(
        active=active,
        active_mcu=pads,
        local_controls=local,
        binding=binding,
        parts=parts,
        physical=physical,
        mcu=m,
        chip=chip,
        ambient=[a, b],
        rise=rise,
        vin=pair(p["input_connector_v"]),
        rail=pair(p["output_spec_v"]),
        external_ma=next(
            v["current_a"] for v in p["domains"] if v["name"] == "external"
        )
        * 1e3,
    )


def scalar(v):
    need(finite(v) and v >= 0, "nonnegative scalar")
    return v


def bound(values):
    a, b = pair(values)
    return max(abs(a), abs(b))


def idle_contacts(pins, contacts):
    for pin, net in pins.items():
        x = contacts[pin]
        need(
            x["net"] == net
            and x["state"] == ("nc" if net is None else "open")
            and bound(x["a"]) == 0,
            "unmated contact",
        )
        if "v" in x:
            pair(x["v"])


def activity(x, peak):
    need(peak > 0, "zero active current")
    lo = pair(x.get("low_v"))
    hi = pair(x.get("high_v"))
    need(
        contains(x["v"], lo) and contains(x["v"], hi) and lo[1] < hi[0],
        "logic states outside envelope",
    )


def header(ctx, ref, doc, checks):
    item = ctx["parts"][ref]
    card = item["conditions"]
    pins = ctx["physical"][ref]
    need(set(doc["contacts"]) == pins.keys(), "missing pin")
    link = doc.get("connection", "mated")
    if link == "unmated":
        idle_contacts(pins, doc["contacts"])
        return ["unmated"]
    need(link == "mated", "unknown connection")
    missing = []
    active = ctx["active"][ref]
    coverage = doc.get("coverage", {})
    need(
        contains(coverage.get("ambient_c"), ctx["ambient"])
        and contains(coverage.get("input_v"), ctx["vin"])
        and scalar(coverage.get("available_external_ma")) >= ctx["external_ma"],
        "application coverage",
    )
    need(
        doc["mate"] == card["mate_candidate"]
        and doc["orientation"] == "verified_pin_map"
        and doc["alignment"] == "worst_case_clear"
        and doc["joint_rating"] == "installed_array_all_returns"
        and doc["derating_basis"] == "simultaneous_hot"
        and doc["ground_model"] == "signed_including_external_offsets",
        "unsupported mating evidence",
    )
    need(
        doc["mechanical_margin_um"] > 0 and finite(doc["mechanical_margin_um"]),
        "mating margin",
    )
    power = 0
    voltage = [0.0]
    max_ground = 0.0
    for pin, net in pins.items():
        x = doc["contacts"][pin]
        need(x["net"] == net, "mating wire order")
        peak = bound(x["a"])
        state = x.get("state", "nc" if net is None else "connected")
        need(
            state in ("connected", "open", "nc") and (state == "nc") == (net is None),
            "contact state",
        )
        if state != "connected":
            need(peak == 0, "idle contact current")
        if "sense" in x:
            need(
                net == "VCC"
                and state == "connected"
                and peak == 0
                and x["sense"] == "unloaded_reference",
                "reference state",
            )
        elif net == "VCC" and state == "connected" and peak == 0:
            missing.append(pin + "_unresolved_reference_load")
        if pin in active:
            if state == "open":
                missing.append(pin + "_open_signal")
            else:
                activity(x, peak)
        elif net is not None and net not in ctx["local_controls"]:
            if net not in {"GND", "VCC", "VIN", "VEXT"}:
                missing.append(pin + "_unmodeled_control")
            elif state == "open":
                missing.append(pin + "_open_supply_or_reference")
        voltage.extend(pair(x["v"]))
        if net == "GND":
            max_ground += peak
        if net in {"VCC", "VEXT"}:
            need(x["v"][1] > 0, "supply omitted")
            checks[pin + "_rail_low_v"] = x["v"][0] - ctx["rail"][0]
            checks[pin + "_rail_high_v"] = ctx["rail"][1] - x["v"][1]
        if net == "VEXT" and state == "connected":
            need(peak * 1e3 >= ctx["external_ma"], "output duty omitted")
        if net == "VIN" and state == "connected":
            need(
                peak * 1e3 >= ctx["external_ma"]
                and x["v"][0] <= ctx["vin"][0]
                and x["v"][1] >= ctx["vin"][1],
                "input span",
            )
        if state == "connected" or "hot_limit_a" in x:
            limit = scalar(x.get("hot_limit_a"))
            need(
                limit <= card["per_contact_a_max"]
                and (limit > 0 or state != "connected"),
                "contact schedule",
            )
            checks[pin + "_ampere"] = limit - peak

        checks[pin + "_temperature"] = card["ta_c"][1] - scalar(x["hot_c"])
        checks[pin + "_rise"] = ctx["rise"] - scalar(x["rise_k"])
        need(
            x["hot_c"] >= ctx["ambient"][1]
            and x["hot_c"] <= ctx["ambient"][1] + x["rise_k"] + 1e-10,
            "hot contact",
        )
        if state == "connected" or "limit_c" in x:
            need(
                contains(x.get("limit_c"), [ctx["ambient"][0], x["hot_c"]]),
                "derating coverage",
            )
        if state == "connected" or "pair_mohm_max" in x:
            power += peak * peak * scalar(x.get("pair_mohm_max"))
            need(
                x["pair_mohm_max"] >= card["conditioned_mohm_max"],
                "conditioned contact resistance",
            )
    if "VIN" in pins.values() and not missing:
        need(max_ground * 1e3 >= ctx["external_ma"], "return capacity omitted")
    if active and max_ground == 0:
        missing.append("local_return_unproven")
    working = scalar(doc.get("mated_working_vdc"))
    need(working > 0, "mated working voltage")
    checks["insulation_v"] = min(card["rated_vdc"], working) - (
        max(voltage) - min(voltage)
    )
    checks["array_loss_mw"] = scalar(doc["allowed_loss_mw"]) - power
    checks["insulation_mohm"] = (
        scalar(doc["insulation_mohm_min"]) - card["insulation_mohm_min"]
    )
    return missing


def supply_consistency(doc, checks, spread_limit):
    """Difference constraints in mV over one common VDDA and both digital pins.

    A reviewed joint bound can be tighter than the Cartesian product of two
    marginal envelopes. Disjoint constraints, including inconsistent cycles,
    are contradictions. Missing joint evidence is safe only if the remaining
    bounds prove the corresponding limit without assuming correlation.
    """
    digital = ("VDD_1", "VDD_2")
    names = ("reference", "VDDA", *digital)
    d = {(k, k): Q(0) for k in names}

    def constrain(x, y, lo, hi):
        # d[x,y] is an upper bound for x-y.
        for edge, value in (((x, y), hi), ((y, x), -lo)):
            d[edge] = min(d.get(edge, value), value)

    for name in names[1:]:
        lo, hi = pair(doc["voltage"][name])
        constrain(name, "reference", Q(str(lo)) * 1000, Q(str(hi)) * 1000)
    joint = doc.get("vdda_minus_vdd_mv", {})
    need(type(joint) is dict and joint.keys() <= set(digital), "unknown supply pair")
    for pin, values in joint.items():
        lo, hi = pair(values)
        checks[pin + "_ordering_mv"] = lo
        constrain("VDDA", pin, Q(str(lo)), Q(str(hi)))
    limit = Q(str(spread_limit))
    if "vdd_spread_mv" in doc:
        spread = Q(str(scalar(doc["vdd_spread_mv"])))
        checks["vdd_spread_mv"] = float(limit - spread)
        constrain(*digital, -spread, spread)

    for k in names:
        # Use the preceding stage only, including for negative cycles.
        prev = d.copy()
        for i in names:
            for j in names:
                if (i, k) in prev and (k, j) in prev:
                    upper = prev[i, k] + prev[k, j]
                    d[i, j] = min(d.get((i, j), upper), upper)
    cycle = min(d[k, k] for k in names)
    checks["supply_interval_consistency_mv"] = float(cycle)
    missing = []
    if cycle < 0:
        return missing
    for pin in digital:
        if pin not in joint:
            lo, hi = -d[pin, "VDDA"], d["VDDA", pin]
            if lo < 0 <= hi:
                missing.append(pin + "_ordering_unproven")
            else:
                checks[pin + "_derived_ordering_mv"] = float(hi if hi < 0 else lo)
    if "vdd_spread_mv" not in doc:
        a, b = digital
        minimum = max(-d[a, b], -d[b, a], Q(0))
        maximum = max(d[a, b], d[b, a])
        if minimum <= limit < maximum:
            missing.append("vdd_spread_unproven")
        else:
            worst = minimum if minimum > limit else maximum
            checks["derived_vdd_spread_mv"] = float(limit - worst)
    return missing


def chip(ctx, ref, doc, checks):
    spec = ctx["chip"]
    card = ctx["parts"][ref]["conditions"]
    need(
        doc["mode"] == "simultaneous_interfaces_and_reset"
        and doc["startup"] == "vdda_first_vddio2_requires_vdd"
        and doc["injection"] == "bounded_all_states"
        and doc["logic"] == "guaranteed_operating_corners",
        "missing PVT or startup",
    )
    need(
        set(doc["voltage"])
        == set(spec["pin_feed_range_v"]) - {"VDD"} | {"VDD_1", "VDD_2"},
        "feed coverage",
    )
    for label, interval in doc["voltage"].items():
        lower, upper = spec["pin_feed_range_v"][label.split("_")[0]]
        lo, hi = pair(interval)
        checks[label + "_min_v"] = lo - (2.0 if lower == "VDD" else lower)
        checks[label + "_max_v"] = upper - hi
    missing = supply_consistency(doc, checks, card["pad_spread_abs_max_mv"])
    checks["ground_spread_mv"] = card["pad_spread_abs_max_mv"] - scalar(
        doc["ground_spread_mv"]
    )
    checks["fall_us_per_v"] = (
        scalar(doc["minimum_fall_us_per_v"]) - spec["falling_min_us_per_v"]
    )
    need(
        scalar(doc["pd_mw"]) > 0 and scalar(doc["junction_max_c"]) >= ctx["ambient"][1],
        "power scope",
    )
    checks["power_mw"] = card["package_power_mw_at_85c"] - scalar(doc["pd_mw"])
    checks["junction_c"] = spec["junction_c"][1] - scalar(doc["junction_max_c"])
    checks["rise_k"] = ctx["rise"] - scalar(doc["rise_k"])
    pins = ctx["physical"][ref]
    need(doc["pin_ma"].keys() == pins.keys(), "pin current scope")
    groups = dict(supply=0, ground=0, io=0, io2=0)
    for pin, net in pins.items():
        mag = bound(doc["pin_ma"][pin])
        if net is None:
            need(mag == 0, "NC draw")
        if int(pin) in spec["pins"].values():
            groups["ground" if net == "GND" else "supply"] += mag
            checks[pin + "_ma"] = spec["per_supply_absolute_ma"] - mag
        else:
            checks[pin + "_ma"] = (
                min(card["io_absolute_ma"], spec["io_source_test_ma"]) - mag
            )
            groups["io"] += mag
            if int(pin) in spec["io2_pads"]:
                groups["io2"] += mag
    need(
        min(groups["supply"], groups["ground"], groups["io"]) > 0, "missing active load"
    )
    for k, limit in [
        ("supply", spec["ivdd_absolute_ma"]),
        ("ground", spec["ivss_absolute_ma"]),
        ("io", spec["io_total_absolute_ma"]),
        ("io2", spec["io2_source_absolute_ma"]),
    ]:
        checks[k + "_ma"] = limit - groups[k]
    return missing


def evaluate(ctx, docs):
    need(set(docs) <= ctx["physical"].keys(), "extraneous ratings")
    result = {}
    for ref, pins in ctx["physical"].items():
        item = ctx["parts"][ref]
        mcu = ref == ctx["mcu"]
        card = item["conditions"]
        lower, upper = pair(card["temp_c" if mcu else "ta_c"])
        a, b = ctx["ambient"]
        checks = {"ambient_low_c": a - lower, "ambient_high_c": upper - b}
        data = docs.get(ref)
        incomplete = []
        if data is not None:
            idle = not mcu and data.get("connection") == "unmated"
            need(
                data["mpn"] == item["mpn"]
                and data["pvt"]
                == ("unmated_idle" if idle else "full_rated_input_load_temperature")
                and digest(data["review_sha256"]),
                "rating record",
            )
            if mcu:
                incomplete = chip(ctx, ref, data, checks)
                # A DC-only high impedance model cannot establish the active
                # application envelope, including input charging transients.
                incomplete.extend(
                    pin + "_unresolved_activity"
                    for pin in sorted(ctx["active_mcu"])
                    if bound(data["pin_ma"][pin]) == 0
                )
            else:
                incomplete = header(ctx, ref, data, checks)
        failed = [k for k, v in checks.items() if v < 0]
        status = (
            "FAIL" if failed else "UNKNOWN" if data is None or incomplete else "PASS"
        )
        result[ref] = dict(
            mpn=item["mpn"],
            status=status,
            limits=checks,
            violations=failed,
            pins=pins,
            review_sha256=data["review_sha256"] if data else None,
            source=item["source"],
            requires=card["requires"] if data is None or incomplete else None,
        )
        if incomplete:
            result[ref]["inactive_or_unmodeled"] = incomplete
    return dict(
        binding=ctx["binding"],
        components=result,
        failed=[k for k, v in result.items() if v["status"] == "FAIL"],
        missing=[k for k, v in result.items() if v["status"] == "UNKNOWN"],
        scope="Fitted application ratings only. No production or hardware conclusion.",
    )


def audit(pkg, erc, rules):
    ctx = context(pkg, erc, rules)
    return evaluate(ctx, archive(ctx["binding"]))
