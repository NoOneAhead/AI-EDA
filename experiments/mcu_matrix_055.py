"""Final-design evidence for certified operating and independent DC bounds.

The verifier never edits a case, obtains network data or promotes a sensitivity.
Review files are repository-owned artifacts, outside the generated package.
"""

from hashlib import sha256
import json
from pathlib import Path

from mcu_accuracy_055 import contains, digest, finite, need, pair, pinned, same

DOMAINS = ("domains", "declared_domains")


def fingerprint(obj):
    return sha256(
        json.dumps(
            obj,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()


def authority(source_hash):
    need(digest(source_hash), "source digest")
    path = (
        Path(__file__).resolve().parent / "mcu_accuracy_055" / (source_hash + ".json")
    )
    if not path.is_file():
        return {}
    data = pinned(path)
    need(
        data["schema"] == "RailReview/1" and data["source_sha256"] == source_hash,
        "unbound board review",
    )
    # A hash typed into a design or generated report is never authority.
    # The reviewed private archive must also supply the original evidence.
    for grade in ("operating", "matrix"):
        record = data.get(grade)
        if record is None:
            continue
        key = record["artifact_sha256"]
        need(set(record) == {"artifact_sha256"} and digest(key), "evidence digest")
        raw = (path.parent / (key + ".evidence")).read_bytes()
        need(sha256(raw).hexdigest() == key, "evidence archive")
        evidence = json.loads(raw)
        need(
            evidence["schema"] == "IndependentRailProof/1"
            and evidence["kind"] == grade,
            "wrong archive",
        )
        same(data["binding"], evidence["binding"], "evidence identity")
        data[grade] = dict(evidence["payload"], artifact_sha256=key)
    return data


def citation(proof, grade):
    return (
        proof["grade"] == grade
        and digest(proof["artifact_sha256"])
        and isinstance(proof["locator"], str)
        and bool(proof["locator"].strip())
    )


def identities(d, source_hash, solved):
    route = fingerprint(d["routes"])
    indexes = {}
    for item in solved:
        key = item["matrix_sha256"]
        need(
            digest(key)
            and key not in indexes
            and item["routes_sha256"] == route
            and digest(item["request_sha256"])
            and digest(item["exe_sha256"])
            and item["copper_c"] == 75
            and finite(item["residual_a"])
            and 0 <= item["residual_a"] <= 1e-7,
            "matrix binding",
        )
        indexes[key] = {
            k: item[k]
            for k in (
                "request_sha256",
                "exe_sha256",
                "copper_c",
                "grid_um",
                "refine",
                "contact_refine_max",
                "nodes",
            )
        }
    return dict(
        source_sha256=source_hash, routes_sha256=route, board=d["key"], matrices=indexes
    )


def evaluate_operating(d, proof):
    """Numerical coverage of actual conditions over *all* operating currents.
    A pressure-only domain is not the same set, even if its net total is larger.
    """
    p = d["supply_audit"]
    need(
        citation(proof, "certified_all_active_corners")
        and p["checks"]["full_rating_accuracy"] is True,
        "joint rating",
    )
    budget = p["demand"]["rails"]
    need(
        set(budget) == set(proof["branch_upper_ma"]) == {"VIN", "VCC", "VEXT"},
        "rail coverage",
    )
    for key, row in budget.items():
        claimed = proof["branch_upper_ma"][key]
        need(set(claimed) == set(row["branches"]), "branch set")
        for name, b in row["branches"].items():
            need(
                finite(b["max_ma"])
                and finite(claimed[name])
                and 0 <= b["max_ma"] <= claimed[name],
                "actual demand coverage",
            )
    need(
        contains(
            p["accuracy"]["rails"]["VCC"]["required"]["ambient_to_film_c"],
            proof["passives_c"],
        ),
        "passive temperatures",
    )
    need(contains(proof["ambient_c"], d["source"]["ambient_c"]), "ambient coverage")
    need(contains(proof["connector_v"], p["input_connector_v"]), "line coverage")
    ctrl = p["source"]["controller"]
    controller = p["supply_groups"]["actual_operating_upper_ma"]
    need(
        finite(controller) and 0 < controller < ctrl["ivdd_absolute_ma"],
        "controller upper bound reaches absolute stress",
    )
    need(
        contains(ctrl["junction_c"], proof["controller_junction_c"]),
        "controller temperature",
    )
    for net, record in p["accuracy"]["rails"].items():
        q = record["required"]
        joint = record["basis"]["joint"]
        limits = proof["regulators"][q["id"]]
        for field in ("input_v", "enable_v", "en_minus_in_v", "junction_c", "load_ma"):
            need(contains(joint[field], limits[field]), field)
        need(contains(q["limits"]["junction_c"], limits["junction_c"]), "junction")
        need(contains(limits["load_ma"], q["load_ma"]), "idle and peak")
        # All positive terminals including external output and local preloads,
        # with their applicable local returns, are part of this reviewed envelope.
        ports = proof["positive_terminals_v"][net]
        need(
            set(ports) == set(d["schematic"]["nets"][net])
            and all(contains(q["output_spec_v"], x) for x in ports.values()),
            "delivered output range",
        )
        need(contains(joint["output_v"], ports[q["id"] + ".5"]), "output pin")
    regulators = {p["regulator_id"], p["split"]["reg"]}
    need(set(proof["regulators"]) == regulators, "regulator set")
    # At the certified high-load operating bound every source must be
    # assigned once. Demand a reviewed energy partition and individual
    # junction bounds, not just an ambient-temperature assertion.
    devices = regulators | {d["mux"]["controller"]}
    heat = proof["package_partition"]
    need(set(heat) == devices, "thermal coverage")
    for name, entry in heat.items():
        power = entry["heat_w"]
        paths = entry["outward_w"]
        need(
            finite(power)
            and power > 0
            and set(paths) == {"board", "ambient"}
            and all(finite(t) for t in paths.values()),
            "package heat paths",
        )
        same(power, sum(paths.values()), "heat balance")
    v = proof["steady"]
    need(
        finite(v["vdda_minus_digital_min_uv"])
        and v["vdda_minus_digital_min_uv"] >= 0
        and finite(v["max_bank_spread_mv"])
        and 0 <= v["max_bank_spread_mv"] <= ctrl["max_pin_difference_mv"],
        "pin ordering",
    )
    seq = proof["sequence"]
    need(
        all(
            finite(seq[k])
            for k in (
                "max_digital_above_vdda_v",
                "vddio2_without_vdd_us",
                "vdd_fall_us_per_v",
                "vdda_fall_us_per_v",
            )
        )
        and seq["max_digital_above_vdda_v"] <= 0
        and seq["vddio2_without_vdd_us"] == 0
        and min(seq["vdd_fall_us_per_v"], seq["vdda_fall_us_per_v"])
        >= ctrl["falling_min_us_per_v"],
        "ramp",
    )
    return True


def observations(d, dc, report):
    """All signs preserved. Units are microvolts even for drop intervals."""
    x = {}

    def point(name, val, scale):
        need(name not in x and finite(val), "unique observations")
        x[name] = val * scale

    def span(name, values, scale):
        low, high = pair(values)
        point(name + "/lo", low, scale)
        point(name + "/hi", high, scale)

    need(
        report["board"] == d["key"]
        and report["matrix_sha256"] == dc["matrix_sha256"]
        and report["routes_sha256"] == dc["routes_sha256"]
        and report["grid_um"] == dc["grid_um"]
        and report["refine"] == dc["refine"]
        and report["request_sha256"] == dc["request_sha256"]
        and report.get("engine", report.get("exe_sha256")) == dc["exe_sha256"],
        "stale replay",
    )
    expected = {
        v["id"] for v in d["physical"]["cases"] + [d["supply_audit"]["case_envelope"]]
    }
    cases = report["terminal_voltage"]["cases"]
    need(
        expected == {i["id"] for i in cases} and cases and len(expected) == len(cases),
        "terminal coverage",
    )
    for case in cases:
        for key, value in case["terminal_difference_mv"].items():
            point("case/" + case["id"] + "/" + key, value, 1000)
        point("margin/sample/" + case["id"], case["VDDA_margin_mv"], 1000)
        for key, value in case["local_supply_v"].items():
            span("supply/" + case["id"] + "/" + key, value, 1e6)
    for mode in DOMAINS:
        b = report["terminal_voltage"]["bounds"][mode]
        point("margin/vdda/" + mode, b["minimum_VDDA_mv"], 1000)
        point(
            "margin/bank/" + mode,
            d["supply_audit"]["source"]["controller"]["max_pin_difference_mv"]
            - b["largest_same_bank_spread_mv"],
            1000,
        )
        point("margin/rail/" + mode, report[mode]["margin_mv"], 1000)
        for name, value in b["VDDA_to_digital"].items():
            span("differential/" + mode + "/" + name, value["interval_mv"], 1000)
        for name, value in b["local_supplies"].items():
            span("local/" + mode + "/" + name, value["v"], 1e6)
        for term in report[mode]["domains"]:
            span("drop/" + mode + "/" + term["name"], term["interval_mv"], 1000)
        for ident, reg in dc["regulators"].items():
            for name in ("in", "en", "en_minus_in"):
                span(
                    "regulator/" + mode + "/" + ident + "/" + name,
                    reg[name][mode]["pressure_v"],
                    1e6,
                )
    point("margin/return", dc["bias_return"]["coverage_margin_mv"], 1000)
    return x


def enclosure(observed, reference, target):
    need(
        set(reference) == set(observed) and observed and finite(target) and target > 0,
        "independent scope",
    )
    lower = upper = 0.0
    for key, val in observed.items():
        lo, hi = pair(reference[key])
        need(finite(val) and hi - lo <= target, "reference uncertainty")
        lower = max(lower, lo - val, val - hi)
        upper = max(upper, abs(val - lo), abs(val - hi))
        # Near the VDDA boundary a negative lower endpoint cannot be clipped.
        if key.startswith(("margin/", "differential/")):
            need(min(lo, val) >= 0, "signed reference or sample violation")
    need(upper <= target, "independent tolerance")
    return [lower, upper]


def evaluate_matrix(d, solved, reports, proof):
    need(
        citation(proof, "independent_certified_dc_enclosure")
        and len(solved) == len(reports) >= 2,
        "reference grade",
    )
    need(
        proof["artifact_sha256"] not in {v["matrix_sha256"] for v in solved},
        "self-reference",
    )
    need(
        len({(r["refine"], r["contact_refine_max"], r["exe_sha256"]) for r in solved})
        == 1,
        "mixed refinement",
    )
    errors = []
    for dc, report in sorted(
        zip(solved, reports, strict=True), key=lambda z: -z[0]["grid_um"]
    ):
        values = observations(d, dc, report)
        lower, upper = enclosure(
            values, proof["independent_uv"], proof["target_abs_uv"]
        )
        if errors:
            last = errors[-1]
            need(
                dc["grid_um"] < last["pitch_um"]
                and dc["nodes"] > last["nodes"]
                and (upper < last["error_uv"][0] or upper == last["error_uv"][1] == 0),
                "unproven contraction",
            )
        errors.append(
            dict(
                pitch_um=dc["grid_um"],
                nodes=dc["nodes"],
                error_uv=[lower, upper],
                observations=len(values),
            )
        )
    return errors


def assess(d, source_hash, solved, reports):
    reviewed = authority(source_hash)
    complete = False
    errors = []
    reasons = {}
    cleared = []
    if reviewed:
        same(
            identities(d, source_hash, solved),
            reviewed["binding"],
            "certificate binding",
        )
    for key in ("operating", "matrix"):
        if key not in reviewed:
            reasons[key] = "absent"
            continue
        proof = reviewed[key]
        try:
            if key == "operating":
                complete = evaluate_operating(d, proof)
                cleared = [
                    "ramp_and_sequence_unknown",
                    "package_heat_partition_unknown",
                ]
            else:
                errors = evaluate_matrix(d, solved, reports, proof)
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            reasons[key] = str(exc)
    return dict(
        regulator_output_accuracy_verified=complete,
        mesh_convergence_established=bool(errors),
        accuracy_evidence=dict(
            source_sha256=source_hash,
            review_sha256=fingerprint(reviewed) if reviewed else None,
            cleared=cleared,
            unresolved=reasons,
            errors=errors,
            scope="Certified steady and sequencing envelopes plus independent DC observation error bounds on the verified grids. No inference from adjacent mesh agreement or hardware claim.",
        ),
    )
