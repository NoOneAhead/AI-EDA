"""Per-pin application envelope. Evidence files are external to the generated board."""

from hashlib import sha256
import json
from pathlib import Path
from common_024 import read, sha
from mcu_accuracy_055 import digest, finite, need, pair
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

    def load(name):
        need(digest(name), "archive name")
        raw = (REVIEW_DIR / (name + ".json")).read_bytes()
        need(sha256(raw).hexdigest() == name, "archive content")
        return json.loads(raw)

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
                {v["pin"]: v["net"] for v in s["header_design"]["mating"][ref]}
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
    return dict(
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


def header(ctx, ref, doc, checks):
    item = ctx["parts"][ref]
    card = item["conditions"]
    pins = ctx["physical"][ref]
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
    need(set(doc["contacts"]) == pins.keys(), "missing pin")
    power = 0
    voltage = [0.0]
    max_ground = 0.0
    for pin, net in pins.items():
        x = doc["contacts"][pin]
        need(x["net"] == net, "mating wire order")
        peak = bound(x["a"])
        if net is None:
            need(peak == 0, "NC drive")
        voltage.extend(pair(x["v"]))
        if net == "GND":
            max_ground += peak
        if net in {"VCC", "VEXT"}:
            need(x["v"][1] > 0, "supply omitted")
            checks[pin + "_rail_low_v"] = x["v"][0] - ctx["rail"][0]
            checks[pin + "_rail_high_v"] = ctx["rail"][1] - x["v"][1]
        if net == "VEXT":
            need(peak * 1e3 >= ctx["external_ma"], "output duty omitted")
        if net == "VIN":
            need(
                peak * 1e3 >= ctx["external_ma"]
                and x["v"][0] <= ctx["vin"][0]
                and x["v"][1] >= ctx["vin"][1],
                "input span",
            )
        limit = scalar(x["hot_limit_a"])
        need(0 < limit <= card["per_contact_a_max"], "contact schedule")
        checks[pin + "_ampere"] = limit - peak

        checks[pin + "_temperature"] = card["ta_c"][1] - scalar(x["hot_c"])
        checks[pin + "_rise"] = ctx["rise"] - scalar(x["rise_k"])
        need(
            x["hot_c"] >= ctx["ambient"][1]
            and x["hot_c"] <= ctx["ambient"][1] + x["rise_k"] + 1e-10,
            "hot contact",
        )
        power += peak * peak * scalar(x["pair_mohm_max"])
        need(
            x["pair_mohm_max"] >= card["conditioned_mohm_max"],
            "conditioned contact resistance",
        )
    if "VIN" in pins.values():
        need(max_ground * 1e3 >= ctx["external_ma"], "return capacity omitted")
    checks["insulation_v"] = card["rated_vdc"] - (max(voltage) - min(voltage))
    checks["array_loss_mw"] = scalar(doc["allowed_loss_mw"]) - power
    checks["insulation_mohm"] = (
        scalar(doc["insulation_mohm_min"]) - card["insulation_mohm_min"]
    )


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
    for label in ("VDD_1", "VDD_2"):
        lo = pair(doc["vdda_minus_vdd_mv"][label])[0]
        checks[label + "_ordering_mv"] = lo
    checks["ground_spread_mv"] = card["pad_spread_abs_max_mv"] - scalar(
        doc["ground_spread_mv"]
    )
    checks["vdd_spread_mv"] = card["pad_spread_abs_max_mv"] - scalar(
        doc["vdd_spread_mv"]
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
        if data is not None:
            need(
                data["mpn"] == item["mpn"]
                and data["pvt"] == "full_rated_input_load_temperature"
                and digest(data["review_sha256"]),
                "rating record",
            )
            (chip if mcu else header)(ctx, ref, data, checks)
        failed = [k for k, v in checks.items() if v < 0]
        status = "FAIL" if failed else "UNKNOWN" if data is None else "PASS"
        result[ref] = dict(
            mpn=item["mpn"],
            status=status,
            limits=checks,
            violations=failed,
            pins=pins,
            review_sha256=data["review_sha256"] if data else None,
            source=item["source"],
            requires=card["requires"] if data is None else None,
        )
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
