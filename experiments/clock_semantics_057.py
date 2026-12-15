"""Read-only M07 history and evidence scope. No grading, selection or solver."""

import argparse
import json
import math
from copy import deepcopy
from fractions import Fraction as F
from pathlib import Path
import re

from clock_feedback_053 import need, packet, read, sha, one
from clock_service_056 import audit, digest

PUBLIC = Path("examples/acceptance/public.json")
CONTRACT = Path("docs/acceptance-v1.md")
P0 = "898d5f394d7c925cfe7da511302dcdb755f035b73524ac82209fc3f60d0abacb"
C0 = "54bca8e0ed1118d8b193f393b6d950df30480242d335075405b46fa6312ecc9c"
# Content addresses of published public manifests. No grade is encoded here.
HISTORY = {
    50: "7eba4a73fce56d75d22e641acc7225617cb1a4bed63f4ebc0525b8c6cedac78e",
    51: "8202e3b3a53b2c5ab4b70d94caff28d1b5e593f8dea74ceeafd5d8bb1a8f050f",
    52: "6f4c96ed8fd1c622b6334acac560198f3b53c8cee8b36ad56cd7d3b4ce40628b",
    53: "832823bedc89a82377755912a4f3a3dd76e44d9eae281a69b365232a0424ced3",
    54: "2ed5df84a4e567aedb1bf00e06f9757cd949dbf6b79c72c66f5000ca0e008f8d",
    55: "1b5af3f55a5ca20391ee465d35a7fe492ca91b23f253434cd3bcfbef7cb9cd70",
    56: "2d7a48f9308119645ab093e11317994997db13754b0c43d9374d205f0e5945d9",
}


def close(a, b):
    need(
        type(a) in (int, float)
        and type(b) in (int, float)
        and math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-6),
        "M07 number",
    )


def target():
    need(sha(PUBLIC) == P0 and sha(CONTRACT) == C0, "frozen input changed")
    book = read(PUBLIC)
    row = one(x for x in book["projects"] if x["id"] == 2)
    return book["common"], row


def parse(request, legacy=False):
    _, row = target()
    text = row["requirement"]
    expected = dict(
        text=text,
        op="hardware_brief",
        stage="review",
        size_mm=row["size_mm"],
        layers=row["layers"],
    )
    if legacy:
        expected["recover"] = True
    need(digest(request) == digest(expected), "different requested conditions")
    frequency, cap, rise = one(
        re.findall(
            r"(\d+)\s*kHz\s*下总负载\s*(\d+)\s*pF，上升时间\s*≤\s*(\d+)\s*ns", text
        )
    )
    return dict(
        bus_hz=int(frequency) * 1000,
        total_pf=int(cap),
        rise_limit_ns=int(rise),
        crystal_hz=int(one(re.findall(r"外置\s*(\d+)\s*MHz\s*晶体", text))) * 10**6,
        role=None,
        rate_tolerance=None,
        minimum_payload_bps=None,
        peer_mpn=None,
        interface=one(re.findall(r"[^，。]+条 I²C 总线同时可用", text)),
    )


def sealed_file(file, expected):
    need(sha(file) == expected, "published file hash " + str(file))
    return read(file)


def inputs(v):
    root = Path("output") / f"v0.{v}.0"
    manifest = sealed_file(root / "validation.json", HISTORY[v])

    def result(name):
        return sealed_file(root / name, manifest["files"]["results/" + name])

    matrix = result("briefs/matrix.json")
    need(
        matrix["public"] == P0 and matrix["engine"] == manifest["engine"],
        "public baseline",
    )
    legacy = matrix["results"]["2"]
    source = dict(
        version=f"0.{v}.0",
        engine=manifest["engine"],
        original_status=legacy["status"],
        original_entry=legacy["operation"],
        manifest=HISTORY[v],
    )
    doc = None
    proof = None
    cold = None
    pub = None
    if v < 52:
        pkg = root / "carrier48/package"
        idx = result("carrier48/package/receipt.json")
        proof = result("carrier48/independent.json")["carrier"]
        for name in (
            "source.json",
            "design.json",
            "request.json",
            "schematic.json",
            "cam/manifest.json",
        ):
            need(sha(pkg / name) == idx["entries"][name], "recovery file")
        rev = digest(
            [
                idx["entries"][k]
                for k in (
                    "request.json",
                    "design.json",
                    "schematic.json",
                    "cam/manifest.json",
                )
            ]
        )
        d = read(pkg / "source.json")
        final = read(pkg / "design.json")
        need(
            idx["revision"] == rev
            and idx["source_key"] == d["key"] == final["base_key"]
            and idx["board"] == final["key"],
            "recovery revision",
        )
        need(
            d["schematic"]["bom"] == final["schematic"]["bom"]
            and d["schematic"]["nets"] == final["schematic"]["nets"],
            "recovery netlist",
        )
        identity = dict(
            revision=rev,
            board=idx["board"],
            receipt_sha256=sha(pkg / "receipt.json"),
            source_sha256=sha(pkg / "source.json"),
            request_sha256=sha(pkg / "request.json"),
            routes_sha256=digest(final["routes"]),
        )
        if v == 51:
            doc = sealed_file(
                root / "contract.json",
                "32a44772463e556ba251b58bb79767c50fa57e973cb5bb901d1cc8b0a9675b8d",
            )
            need(doc["evidence_sha256"] == HISTORY[v], "recovery provenance")
        else:
            p = Path("docs/first-board-050.md")
            need(
                sha(p)
                == "ff2c83e865056a76c6a9a22edf9d1ac36402ba99280b1a6fb32a0c5ee7d2b2b8",
                "tracking row",
            )
            text = p.read_text(encoding="utf8")
            source["tracking_status"] = one(re.findall(r"\|M07\|3\|([A-Z]+)\|", text))
            need(rev in text, "different v0.50 revision")
    else:
        folder = root / f"project{v}"
        pkg = folder / "cold/initial/package"
        pub = result("current_public.json")
        doc = result(f"project{v}/contract.json")
        need(
            pub["legacy_sha256"] == sha(root / "briefs/matrix.json")
            and pub["project_sha256"] == sha(folder / "contract.json"),
            "score linkage",
        )
        idx = sealed_file(pkg / "receipt.json", doc["files"]["receipt"])
        d, identity = packet(pkg)
        cold = sealed_file(folder / "cold/cold.json", doc["files"]["cold"])
        if v == 52:
            proof = sealed_file(folder / "limits.json", doc["files"]["limits"])["bus"]
        else:
            proof = sealed_file(
                folder / "audit/clock_feedback.json", doc["files"]["clock_feedback"]
            )
    return dict(
        version=v,
        source=source,
        pkg=str(pkg).replace(chr(92), "/"),
        request=read(pkg / "request.json"),
        data=d,
        identity=identity,
        receipt=idx,
        doc=doc,
        cold=cold,
        proof=proof,
        public=pub,
    )


def linkage(a):
    d = a["data"]
    v = a["version"]
    doc = a["doc"]
    old = a["source"]
    ids = a["identity"]
    request = a["request"]
    idx = a["receipt"]
    spec = parse(request, v < 52)
    need(
        idx["base_spec"]["text"] == request["text"] == d["source"]["text"], "brief copy"
    )
    need(
        idx["board"] == ids["board"] and idx["revision"] == ids["revision"],
        "package linkage",
    )
    if doc:
        need(
            doc["engine"] == old["engine"]
            and doc["revision"] == ids["revision"]
            and doc["board"] == ids["board"]
            and doc["project"] == 2,
            "project revision",
        )
    if v >= 52:
        need(
            idx["execution"]["brief"] == request
            and idx["execution"]["common"] == target()[0],
            "request execution",
        )
        pub = a["public"]
        row = pub["results"]["2"]
        need(
            pub["public"] == P0
            and pub["contract"] == C0
            and pub["engine"] == doc["engine"]
            and pub["original"]["2"] == old["original_status"],
            "origin",
        )
        need(
            doc["groups"] == row["groups"]
            and row["status"] == doc["status"]
            and row["entry"] == "hardware_project",
            "current grade",
        )
        need(
            row["revision"] == ids["revision"]
            and row["routes_sha256"] == ids["routes_sha256"] == doc["routes_sha256"],
            "wrong copper",
        )
        need(
            ("M07" in row["unresolved"]) == (doc["records"]["M07"]["status"] != "PASS"),
            "missing blocker",
        )
        b = a["cold"]
        need(
            b["engine"] == doc["engine"]
            and b["project"] == 2
            and b["public"] == P0
            and b["contract"] == C0
            and b["within_budget"]
            and b["repeated"]
            and len(b["runs"]) == 2,
            "repeat",
        )
        for c in b["runs"]:
            need(
                c["receipt"] == ids["receipt_sha256"]
                and c["board"] == ids["board"]
                and c["revision"] == ids["revision"],
                "cold mismatch",
            )
        if v >= 53:
            need(a["proof"]["inputs"] == ids, "cross-review mismatch")
    return spec


def recovery(a, spec):
    p = a["proof"]
    d = a["data"]
    z = d["electrical"]
    bus = z["i2c"]
    separate = p["clock_tree"]
    nominal = bus["pclk1_hz"] / (bus["ccr"] * sum(bus["duty"]))
    need(
        nominal == spec["bus_hz"] == separate["scl_nominal_hz"]
        and bus["load_pf"] == spec["total_pf"]
        and z["hse"]["hz"] == spec["crystal_hz"],
        "basic counters",
    )
    fast = nominal * (1 + z["hse"]["frequency_fraction"])
    rise = 1e-3 * math.log(7 / 3) * spec["total_pf"] * bus["r_bounds_ohm"][1]
    for x in (bus["rise_ns"], p["i2c"]["rise_ns"]):
        close(x, rise)
    close(separate["stressed_scl_hz"][1], fast)
    close(nominal - fast, separate["margin_to_400khz_at_positive_drift"])
    if a["doc"]:
        row = a["doc"]["records"]["M07"]
        close(row["evidence"]["rate_margin_hz"], nominal - fast)
        close(row["evidence"]["rc_margin_ns"], spec["rise_limit_ns"] - rise)
        status = row["status"]
    else:
        status = a["source"]["tracking_status"]
    need(
        status
        == ("FAIL" if fast > nominal or rise > spec["rise_limit_ns"] else "UNKNOWN"),
        "old M07",
    )
    return dict(
        status=status,
        model="recovery_fixed_ratio",
        crystal=z["hse"]["mpn"],
        rise_ns=rise,
        nominal_hz=nominal,
        ideal_fast_margin_hz=nominal - fast,
        settled_margin_hz=None,
        finite_target_margin_hz=None,
        installed_hz=None,
    )


def projection(show, target, nominal, speed, rise, high, low):
    expected = [
        key
        for key, value in [
            ("rate_margin_hz", speed),
            ("rise_margin_ns", rise),
            ("high_margin_ns", high),
            ("low_margin_ns", low),
        ]
        if value < 0
    ]
    if target != nominal:
        expected.insert(0, "nominal_rate_hz")
    if show.get("service", {}).get("status") == "FAIL":
        expected.append("physical_service")
    need(
        show["failures"] == expected
        and show["status"] == ("failed" if expected else "conditional"),
        "signal status or missing failure",
    )


def feasibility(target, nominal, ppm, edge_ns):
    # Decimal rendering of the selected model. No inferred measurement.
    ideal = F(str(nominal)) * (1 + F(str(ppm)) / 10**6)
    period = F(10**9, target)
    slack = period - F(10**9, 1) / ideal
    edge = F(str(edge_ns))
    need(edge > 0, "invalid edge bound")
    return dict(
        target_ns=float(period),
        nominal_equality=target == nominal,
        allowed_extra_at_fastest_ns=float(slack),
        minimum_model_extra_ns=float(edge),
        minimum_period_excess_ns=float(edge - slack),
        target_excluded_in_model=edge > slack,
        measured=False,
    )


def modern(a, spec):
    d = a["data"]
    t = d["timing"]
    v = a["version"]
    c = t["contract"]
    k = c["limits"]
    z = c["clock_tree"]["selected"]
    line = c["electrical"]
    show = d["signal_check"]
    proof = a["proof"]
    row = a["doc"]["records"]["M07"]
    metrics = row["evidence"]
    need(
        k["bus_hz"] == spec["bus_hz"]
        and t["conditions"]["bus_pf"] == spec["total_pf"]
        and k["hse_hz"] == spec["crystal_hz"],
        "different stimulus",
    )
    need(show == a["receipt"]["signal_check"], "different signal result")
    need(c["crystal"] in d["schematic"]["bom"].values(), "different crystal")
    target = spec["bus_hz"]
    rise = spec["rise_limit_ns"] - line["rise_ns"]
    close(rise, metrics["rise_margin_ns"])
    close(rise, show["rise_margin_ns"])
    close(line["rise_ns"], c["rise_ns"])
    ppm = c["positive_ppm"]
    close(ppm, t["bus"]["rated_load_positive_ppm"])
    kernel = k["hse_hz"] * z["multiplier"] / (z["pre"] * z["ahb"] * z["apb1"])
    close(kernel, z["pclk_hz"])
    high = z["high_margin_ns"]
    low = z["low_margin_ns"]
    for key in ("high_margin_ns", "low_margin_ns"):
        close(z[key], show[key])
    if v == 52:
        ticks = z["ccr"] * (z["high"] + z["low"])
    else:
        need(
            not z["analog_filter"]
            and line["feedback"]["sync_cycles_per_edge"] == [2, 3],
            "out of profile",
        )
        ticks = (z["scll"] + z["sclh"] + 2) * (z["presc"] + 1) + 2 * (z["dnf"] + 2)
    nominal = kernel / ticks
    close(nominal, z["nominal_hz"])
    fast = nominal * (1 + ppm * 1e-6)
    ideal = target - fast
    report = dict(
        status=row["status"],
        crystal=c["crystal"],
        rise_ns=line["rise_ns"],
        nominal_hz=nominal,
        ideal_fast_margin_hz=ideal,
        settled_margin_hz=None,
        finite_target_margin_hz=None,
        installed_hz=None,
        summary_rise_ns=t["bus"]["rise_ns"],
    )
    if v == 52:
        margin = ideal
        close(fast, proof["rated_fast_hz"])
        close(proof["rise_ns"], line["rise_ns"])
        need(
            proof["mounted_frequency"] is None
            and proof["missing"] == metrics["unverified"],
            "F103 missing evidence",
        )
        report.update(model="fixed_ratio_no_delay_credit")
    else:
        e = line["feedback"]
        need(not e["settled_low_verified"], "settled condition changed")
        t0 = 1e9 / fast
        slow = (ticks + 2) * 1e9 / (kernel * (1 - ppm * 1e-6))
        upper = 1e9 / (t0 + line["limits"]["fast_cross_ns"])
        lower = 1e9 / (slow + line["rise_ns"] + line["sink"]["assumed_bus_fall_ns"])
        conditional = 1e9 / (t0 + e["release_to_input_low_threshold_min_ns"])
        margin = target - conditional
        close(conditional, proof["original"]["bound_if_settled_hz"])
        need(
            not proof["original"]["physical_rate_confirmed"]
            and proof["physical_service_hz"] is None,
            "unsupported rate claim",
        )
        service = metrics["service"]
        need(
            service == show["service"]
            and service["status"] == "UNKNOWN"
            and service["guaranteed_hz"] is None
            and metrics["missing"] == show["unverified"]
            and "physical_400khz_service" in metrics["missing"],
            "evidence substitution",
        )
        close(fast, service["ideal_edge_high_hz"])
        close(conditional, service["settled_release_high_hz"])
        need(
            service["target_hz"] == target == service["nominal_counter_hz"]
            and service["finite_edges_reach_target"] is (lower <= target <= upper),
            "edge scope",
        )
        for pair in (
            metrics["model_interval_hz"],
            z["an4235_hz"],
            t["bus"]["an4235_hz"],
        ):
            for u, w in zip([lower, upper], pair, strict=True):
                close(u, w)
        external = z["external_scl"]
        need(
            external["guaranteed_hz"] is None and not external["peer_verified"],
            "borrowed role",
        )
        if v >= 55:
            proof = c["fitted_proof"]
            need(
                proof["source"] is None
                and not proof["bounds"]
                and proof["m07"]["status"] == service["status"]
                and proof["m07"]["guaranteed_hz"] == service["guaranteed_hz"],
                "missing registered evidence",
            )
            close(max(0, target - upper), proof["m07"]["finite_edge_shortfall_hz"])
            need(
                show["unverified"] == proof["missing"] + proof["violations"],
                "dropped fitted failure",
            )
        report["period_budget"] = feasibility(
            target, nominal, ppm, line["limits"]["fast_cross_ns"]
        )
        need(
            report["period_budget"]["target_excluded_in_model"] == (upper < target),
            "period budget",
        )
        report.update(
            model="synchronized_settled_upper",
            settled_margin_hz=margin,
            finite_target_margin_hz=upper - target,
            conditional_scl_window=external["window_in_model"],
            hardware_in_missing="hardware" in metrics["missing"],
        )
    close(target - z["fast_hz"], margin)
    close(margin, metrics["frequency_margin_hz"])
    close(margin, show["rate_margin_hz"])
    projection(show, target, nominal, margin, rise, high, low)
    bad = (
        bool(show["failures"]) or min(rise, margin, high, low) < 0 or nominal != target
    )
    need(row["status"] == ("FAIL" if bad else "UNKNOWN"), "archived grade")
    return report


def replay(a):
    spec = linkage(a)
    result = recovery(a, spec) if a["version"] < 52 else modern(a, spec)
    return dict(
        **a["source"],
        identity=a["identity"],
        package=a["pkg"],
        score_kind="explicit_recovery" if a["version"] < 52 else "public_project",
        project_status=None
        if a["public"] is None
        else a["public"]["results"]["2"]["status"],
        controller=a["data"]["mux"]["mpn"],
        m07=result,
    )


def controls(cases):
    def signal_only(a):
        s = a["data"]["signal_check"]
        s["service"]["guaranteed_hz"] = s["service"]["nominal_counter_hz"]
        a["receipt"]["signal_check"] = deepcopy(s)
        a["doc"]["records"]["M07"]["evidence"]["service"] = deepcopy(s["service"])

    def forged_projection(x):
        for item in (x["data"], x["receipt"]):
            item["signal_check"].update(status="conditional", failures=[])

    changes = [
        (52, "hide_signal_failure", forged_projection),
        (50, "remove_recovery", lambda x: x["request"].pop("recover")),
        (
            51,
            "hide_old_failure",
            lambda x: x["doc"]["records"]["M07"].update(status="PASS"),
        ),
        (
            52,
            "borrow_summary",
            lambda x: x["doc"]["records"]["M07"]["evidence"].update(
                rise_margin_ns=300 - x["data"]["timing"]["bus"]["rise_ns"]
            ),
        ),
        (53, "reuse_clock_equal_numbers", lambda x: x.update(proof=cases[54]["proof"])),
        (54, "reuse_other_cold", lambda x: x.update(cold=cases[53]["cold"])),
        (
            55,
            "change_original_wording",
            lambda x: x["request"].update(text=x["request"]["text"] + "仅主模式"),
        ),
        (55, "declare_counter_service", signal_only),
        (
            55,
            "switch_frequency_semantics",
            lambda x: x["doc"]["records"]["M07"]["evidence"].update(
                frequency_margin_hz=-22.0
            ),
        ),
        (
            55,
            "claim_peer",
            lambda x: x["data"]["timing"]["contract"]["clock_tree"]["selected"][
                "external_scl"
            ].update(peer_verified=True),
        ),
        (
            55,
            "claim_actual_rate",
            lambda x: x["proof"]["original"].update(physical_rate_confirmed=True),
        ),
        (
            55,
            "zero_residual",
            lambda x: x["data"]["timing"]["contract"]["fitted_proof"]["m07"].update(
                finite_edge_shortfall_hz=0
            ),
        ),
        (
            55,
            "promote_status",
            lambda x: x["doc"]["records"]["M07"].update(status="PASS"),
        ),
        (
            55,
            "omit_open_condition",
            lambda x: x["doc"]["records"]["M07"]["evidence"]["missing"].remove(
                "remote_endpoint"
            ),
        ),
        (
            55,
            "admit_external_source",
            lambda x: x["data"]["timing"]["contract"]["fitted_proof"].update(
                source={"scope": "external"}
            ),
        ),
        (
            55,
            "modified_budget",
            lambda x: x["receipt"]["execution"]["common"]["budget"].update(
                manual_edits=1
            ),
        ),
    ]
    rejected = {}
    for v, name, edit in changes:
        a = deepcopy(cases[v])
        edit(a)
        try:
            replay(a)
        except (KeyError, ValueError) as exc:
            rejected[name] = str(exc)
        else:
            raise AssertionError(name)
    return rejected


def current(package):
    check = audit(package)
    brief = parse(read(Path(package) / "request.json"))
    model = check["model"]
    assembled = check["m07"]
    need(
        assembled["guaranteed_hz"] is None and assembled["status"] == "UNKNOWN",
        "profile needs reassessment",
    )
    data = read(Path(package) / "source.json")
    c = data["timing"]["contract"]
    s = data["signal_check"]
    projection(
        s,
        brief["bus_hz"],
        model["count_hz"],
        model["overspeed_margin_hz"],
        s["rise_margin_ns"],
        s["high_margin_ns"],
        s["low_margin_ns"],
    )
    period = feasibility(
        brief["bus_hz"],
        model["count_hz"],
        c["positive_ppm"],
        c["electrical"]["limits"]["fast_cross_ns"],
    )
    need(
        period["target_excluded_in_model"] == (model["an4235_margin_hz"] < 0),
        "live clock budget",
    )
    return dict(
        scope="Engineering review, no acceptance score",
        period_budget=period,
        frozen=brief,
        identity=check["identity"],
        counters_hz=model["count_hz"],
        installed=assembled,
        unverified=check["unverified"],
        violations=check["violations"],
        ideal_fast_margin_hz=brief["bus_hz"] - model["zero_slope_upper_hz"],
        settled_margin_hz=model["overspeed_margin_hz"],
        finite_target_margin_hz=model["an4235_margin_hz"],
        externally_clocked=check["scopes"]["externally_clocked"],
    )


def run(package=None, mutate=False):
    history = {v: inputs(v) for v in HISTORY}
    result = [replay(a) for a in history.values()]
    return dict(
        schema="M07History/1",
        public_sha256=P0,
        contract_sha256=C0,
        original=parse(history[max(history)]["request"]),
        published=result,
        current=None if package is None else current(package),
        rejected=controls(history) if mutate else {},
        method=sha(Path(__file__)),
        review_files={
            name: sha(Path(name))
            for name in (
                "src/design/mcu_brief.rs",
                "src/hdi/carrier/project.rs",
                "src/hdi/clock/proof.rs",
                "src/hdi/clock/proof/admission.rs",
                "experiments/clock_service_056.py",
                "experiments/clock_feedback_053.py",
                "experiments/clock_fitted_055.py",
                "experiments/contract_053.py",
                "library/timing/fitted_clock.json",
            )
        },
        definitions=dict(
            ideal_fast_margin_hz="limit minus rated fastest counter rate, no slew",
            settled_margin_hz="limit minus conditional rate ceiling, crediting settled low",
            finite_target_margin_hz="AN4235 upper rate minus target. Model mismatch does not prove hardware failure.",
            installed_hz="Only admissible PVT evidence can establish delivered rate. Null means no evidence.",
        ),
        score_modified=False,
        measured=False,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--package", type=Path)
    p.add_argument("--mutate", action="store_true")
    p.add_argument("--out", type=Path, required=True)
    opts = p.parse_args()
    r = run(opts.package, opts.mutate)
    with opts.out.open("x", encoding="utf8") as f:
        json.dump(r, f, allow_nan=False, indent=2, ensure_ascii=False)
    print(
        [(x["version"], x["m07"]["status"]) for x in r["published"]], len(r["rejected"])
    )
