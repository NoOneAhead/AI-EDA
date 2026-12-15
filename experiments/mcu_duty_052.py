"""Check source-bound supply intervals and power ledgers, without launching a solver."""

from argparse import ArgumentParser
from copy import deepcopy
from hashlib import sha256
import json
from math import isfinite, prod
from pathlib import Path

from mcu_modes_052 import cases
from supply_review_052 import require, same

ST = "https://www.st.com/resource/en/datasheet/stm32f103c8.pdf"
TI = "https://www.ti.com/lit/ds/symlink/tps7a20.pdf"
ADI = "https://www.analog.com/media/en/technical-documentation/data-sheets/"
TPS = "3b7c1495906b88f48223f21a9bba1aad2f1d90a673fc3394aa6b5b5ece52ff53"


def sha(data):
    return sha256(data).hexdigest()


def bind(package, dc_path, modes_path):
    raw = {
        path.name: path.read_bytes()
        for path in (
            package / "source.json",
            package / "receipt.json",
            dc_path,
            modes_path,
        )
    }
    require(len(raw) == 4, "distinct evidence names")
    d, r, dc, modes = map(json.loads, raw.values())
    s = sha(raw["source.json"])
    require(
        s
        == dc["source_sha256"]
        == modes["source_sha256"]
        == r["entries"]["source.json"],
        "source digest",
    )
    require(r["board"] == d["key"] == dc["board"] == modes["board"], "revision key")
    routes = json.dumps(
        d["routes"], sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    require(sha(routes) == d["timing"]["routes_sha256"], "trace digest")
    for f in ("design.json", "schematic.json", "request.json", "cam/BOM.csv"):
        require(sha((package / f).read_bytes()) == r["entries"][f], f)
    design = json.loads((package / "design.json").read_bytes())
    require(
        all(design[k] == d[k] for k in ("board", "routes", "schematic", "key")),
        "design/source mismatch",
    )
    require(
        not any(x["qualified"] or x["measured"] for x in (r, dc, modes, d)),
        "unsupported signoff",
    )
    return (
        d,
        dc,
        modes,
        dict(
            revision=r["revision"],
            board=d["key"],
            design_engine=r["engine"],
            sha256={k: sha(v) for k, v in raw.items()},
        ),
    )


def pins(d):
    p = d["supply_audit"]
    device = next(
        x["id"]
        for x in d["board"]["parts"]
        if x["mpn"] == p["source"]["controller"]["mpn"]
    )
    main = [
        d["terminal_map"][device + "." + k] for k in ("VDDA", "VDD_1", "VDD_2", "VDD_3")
    ]
    ground = [
        d["terminal_map"][device + "." + k] for k in ("VSSA", "VSS_1", "VSS_2", "VSS_3")
    ]
    require(len(set(main + ground)) == 8, "non-distinct MCU terminals")
    return main, ground


def bounds(d, dc):
    p = d["supply_audit"]
    lim = p["regulation"]["limits"]
    require(p["source"]["conditions"]["source_sha256"] == TPS, "TI source")
    require(
        lim["rated_ma"] == 300 and lim["loaded_ground_max_ua"] is None,
        "IG and capacity",
    )
    require(
        lim["tolerance_input_v"] == [3.6, 6]
        and lim["tolerance_load_ma"] == [1, 300]
        and lim["output_tolerance"] == 0.015,
        "joint output spec",
    )
    require(
        not p["checks"]["full_rating_accuracy"]
        and p["checks"]["actual_active_upper_ma"] is None,
        "unexpected qualified application",
    )
    require(0 <= dc["residual_a"] < 1e-7 and dc["refine"] > 0, "KCL")
    main, ground = pins(d)
    out = {}
    for name in ("domains", "declared_domains"):
        groups = {b["name"]: b for b in p[name]}
        terms = {row["name"]: row for row in dc[name]["domains"]}
        require(
            set(terms) == set(groups)
            and len(groups) == len(p[name]) == len(dc[name]["domains"]),
            "domain set",
        )
        ctl = groups["controller"]
        require(
            sorted(ctl["feed"]) == sorted(main)
            and sorted(ctl["returns"]) == sorted(ground),
            "cartesian domain",
        )
        reg = ctl["source"]
        require(
            all(v in d["schematic"]["nets"][ctl["net"]] for v in main + [reg[0]]),
            "positive pads",
        )
        require(
            all(
                v in d["schematic"]["nets"][d["board"]["ground"]]
                for v in ground + [reg[1]]
            ),
            "negative pads",
        )
        vin = 0.0
        out_drop = 0.0
        for group, row in terms.items():
            lo, hi = row["interval_mv"]
            require(isfinite(lo) and isfinite(hi) and lo <= 0 <= hi, "signed interval")
            magnitude = max(abs(lo), abs(hi))
            same(magnitude, row["variable_ma_case_mv"], "inconsistent extremum")
            require(
                0 <= row["fixed_ma_case_mv"] <= magnitude + 1e-7, "omitted endpoint"
            )
            positive, negative = row["critical"]
            require(
                positive in groups[group]["feed"]
                and negative in groups[group]["returns"],
                "wrong terminal witness",
            )
            if groups[group]["net"] == "VIN":
                vin = max(vin, magnitude)
            else:
                out_drop = max(out_drop, magnitude)
        same(vin, dc[name]["max_vin_mv"], "input envelope")
        same(out_drop, dc[name]["max_vcc_mv"], "output envelope")
        same(49.5 - out_drop, dc[name]["margin_mv"], "margin")
        lo, hi = terms["controller"]["interval_mv"]
        # For any load vector the interval holds at *every* positive,
        # return pair, so subtracting two rows with one pad fixed cancels it.
        # The bounds for the two different polarities are not additive.
        spread = hi - lo
        low = 3.2505 - hi * 0.001
        high = 3.3495 - lo * 0.001
        ext_lo, ext_hi = terms["external"]["interval_mv"]
        out[name] = dict(
            controller_ma=1000 * ctl["current_a"],
            feed=main,
            returns=ground,
            differential_pairs=len(main) * len(ground),
            vdd_vssa_range_v=[low, high],
            vdd_or_ground_upper_mv=spread,
            absolute_50mv_margin_mv=50 - spread,
            vdda_vdd_300mv_margin_mv=300 - spread,
            operating_2_to_3v6_margin_v=min(low - 2, 3.6 - high),
            spread_within_limit=spread <= 50,
            external_export_range_v=[3.2505 - 0.001 * ext_hi, 3.3495 - 0.001 * ext_lo],
            external_lower_margin_mv=49.5 - ext_hi,
            external_upper_margin_mv=49.5 + ext_lo,
            guaranteed_load_ma=None,
            max_input_drop_mv=vin,
            conditional_voltage_margin_mv=49.5 - out_drop,
            worst_line_v=[4.75 - vin * 0.001, 5.25 + vin * 0.001],
        )
    return out


def regulator_screen(p, dc):
    vin_low, vin_high = dc["domains"]["worst_line_v"]
    max_bank = (
        max(b["current_a"] for b in p["domains"] if b["net"] == "VIN") * 1000
        - 0.001 * p["source"]["conditions"]["ground_stress_ua"]
    )
    min_bank = p["preload"]["min_ma"]
    x = p["capacitors"]
    min_ret = 0.47 / (x["cout_uf"] * 0.9 * 0.85)
    same(min_ret, x["required_retention_fraction"], "effective capacitance criterion")
    require(
        x["effective_actual_uf"] is None and x["esr_actual_mohm"] is None,
        "unexpected capacitor guarantee",
    )
    return dict(
        input_interval_v=[vin_low, vin_high],
        bank_pressure_ma=[min_bank, max_bank],
        stock=dict(
            part=p["part"],
            load_window_inside=1 <= min_bank <= max_bank <= 300,
            voltage_window_inside=3.6 <= vin_low <= vin_high <= 6,
            retention_min_before_bias_aging=min_ret,
            ground_current_max_ma=None,
            status="UNKNOWN",
            missing=[
                "In-operation effective capacitance and ESR",
                "Loaded IGND over the full input and load domain",
                "EN=IN and actual CIN/COUT vs test conditions",
            ],
        ),
        concept_only=[
            dict(
                part="LT3082IST#PBF",
                datasheet=ADI + "3082f.pdf#page=3",
                headroom_required_v=2.0,
                maximum_headroom_at_input_min_v=4.75 - 3.201,
                input_min_spec_margin_v=4.75 - 3.201 - 2.0,
                status="UNSUPPORTED",
                reason="2 V minimum differential for full 9.8..10.2 uA SET guarantee. Insufficient input at the low line even with ideal copper.",
            ),
            dict(
                part="LT1763IS8-3.3#PBF",
                datasheet=ADI + "1763fh.pdf#page=4",
                output_interval_v=[3.220, 3.380],
                required_input_v=[4.3, 20.0],
                required_load_ma=[1, 500],
                conditional_line_load_window=4.3 < vin_low < vin_high < 20
                and 1 < min_bank < max_bank < 500,
                available_copper_drop_before_rerouting_mv=19,
                ground_ua_at_dropout={
                    1: 120,
                    50: 1600,
                    100: 3000,
                    250: 8000,
                    500: 16000,
                },
                status="UNKNOWN",
                reason="Rev H notes 2,4,7. I-grade over rated TJ. Dropout worst ground current at the specified test loads, no interpolation guarantee. Needs new package, local sense, capacitance and complete requalification.",
            ),
        ],
    )


def energy(d, case, run, outputs):
    c = case["conditions"]
    result = run["solved"]
    require(
        result["converged"]
        and result["board"] == d["key"]
        and result["basis"] == c["basis"],
        "solve/selection",
    )
    require(
        result["qualified"] is False
        and result["measured"] is False
        and not result.get("mesh_qualified"),
        "evidence level",
    )
    require(
        result.get("heat_model", "point") == run["heat_model"]
        and result["pitch_um"] == run["pitch_um"]
        and result.get("plane_refinement", 1) == run["plane_refinement"],
        "mesh",
    )
    require(
        abs(result["balance_w"]) < 1e-6 and result["copper_w"] >= 0, "thermal residual"
    )
    same(result["hotspot"][2] - c["ambient_c"], result["max_rise_k"], "hotspot")
    same(
        c["max_rise_c"] - result["max_rise_k"],
        result["thermal_margin_k"],
        "thermal margin",
    )
    p = d["supply_audit"]
    ext = p["split"]["port"]
    net = d["schematic"]["nets"]
    main, ground = pins(d)
    outgoing = {x["ground"] for x in outputs}
    regulator_ids = {p["regulator_id"], p["split"]["reg"]}
    drawn = {k: 0.0 for k in regulator_ids}
    passed = drawn.copy()
    output_a = drawn.copy()
    input_a = drawn.copy()
    joule = export = total = other = source = 0.0
    differences = {}
    delta = []
    gpio = 0
    for job, t in zip(c["loads"], result["terminals"], strict=True):
        require(
            t["source"] == job["source"] and t["sink"] == job["sink"],
            "terminal identity",
        )
        a, g = t["source"]
        b, h = t["sink"]
        v = job["voltage_v"]
        i = job["amps"]
        require(i >= 0 and t["actual_v"] > 0, "current or voltage")
        same(v - 0.001 * (t["feed_mv"] + t["return_mv"]), t["actual_v"], "copper loop")
        slack = (v * c["max_drop_fraction"] - abs(v - t["actual_v"])) * 1000
        same(slack, t["drop_margin_mv"], "drop margin")
        delta.append(slack)
        joule += (v - t["actual_v"]) * i
        for key, mv in [((a, b), t["feed_mv"]), ((g, h), t["return_mv"])]:
            same(differences.setdefault(key, mv), mv, "duplicate physical voltage")
        if a in net["VIN"]:
            parent = b.split(".")[0]
            source += v * i
            input_a[parent] += i
            drawn[parent] += t["actual_v"] * i
        else:
            parent = a.split(".")[0]
            output_a[parent] += i
            passed[parent] += v * i
            total += t["actual_v"] * i
            if t["sink"] == ext:
                export += t["actual_v"] * i
                same(1000 * i, p["current"]["external_ma"], "export demand")
            elif h in outgoing:
                gpio += 1
                if case["mode"] == "source_cmos_split":
                    same(i, 0.008, "static IO test")
                    other += (t["actual_v"] - 0.4) * i
    require(export > 0 and gpio == len(outputs), "load completeness")
    for k in regulator_ids:
        same(
            input_a[k] - output_a[k],
            p["source"]["conditions"]["ground_stress_ua"] * 1e-6,
            "LDO KCL",
        )
    same(joule, result["copper_w"], "copper work")
    ldo = {k: drawn[k] - passed[k] for k in sorted(regulator_ids)}
    require(min(ldo.values()) > 0, "passivity")
    same(sum(ldo.values()) + total + joule, source, "network energy")
    match = source - export - other
    assigned = sum(c["watts"].values())
    same(case["on_board_heat_w"], assigned, "heat vector")
    width, height = d["board"]["size"]
    pitch = run["pitch_um"]
    require(width % pitch == height % pitch == 0, "partial thermal edge cells")
    area = 2 * prod((width, height)) * 1e-12
    pressure = assigned + joule
    avg = pressure / (area * c["h_w_m2k"])
    require(avg <= result["max_rise_k"] + 1e-3, "convection lower bound")
    require(
        result["ok"] == (min(delta) >= 0 and result["thermal_margin_k"] >= 0),
        "condition mismatch",
    )

    def span(pads):
        base = next(
            g
            for a, g in [x["source"] for x in p["domains"] if x["name"] == "controller"]
        )
        if pads == main:
            base = next(
                x["source"][0] for x in p["domains"] if x["name"] == "controller"
            )
        values = [differences[base, pad] for pad in pads]
        return max(values) - min(values)

    return dict(
        pitch_um=pitch,
        model=run["heat_model"],
        input_w=source,
        terminal_w=total,
        copper_w=joule,
        regulator_w=ldo,
        external_w=export,
        gpio_output_after_0v4_w=other if case["mode"] == "source_cmos_split" else None,
        retained_low_rail_w=match,
        thermal_pressure_w=pressure,
        pressure_minus_low_rail_w=pressure - match,
        mixed_case_io_allocation_w=case["remote_allocation_w"],
        energy_residual_w=sum(ldo.values()) + total + joule - source,
        heat_residual_w=result["balance_w"],
        minimum_h_for_average_w_m2k=pressure / (area * c["max_rise_c"]),
        mean_surface_rise_k=avg,
        peak_rise_k=result["max_rise_k"],
        margin_k=result["thermal_margin_k"],
        vdd_spread_mv=span(main),
        ground_spread_mv=span(ground),
        pressure_passed=result["ok"],
    )


def review(d, dc, modes):
    # Only the pure input-side generator is imported. No process or solver.
    expected = cases(d)
    require(
        expected["activity"] == modes["activity"] and modes["status"] == "UNKNOWN",
        "assumptions",
    )
    dc_bound = bounds(d, dc)
    rows = {}
    for case, original in zip(modes["scenarios"], expected["scenarios"], strict=True):
        require({k: case[k] for k in original} == original, "modified scenario")
        data = [energy(d, case, r, modes["activity"]["outputs"]) for r in case["runs"]]
        require(
            len({(r["model"], r["pitch_um"]) for r in data}) == len(data) >= 3
            and sum(r["model"] == "slices" for r in data) >= 2
            and any(r["model"] == "point" for r in data),
            "mesh coverage",
        )
        rows[case["mode"]] = data
    return dict(
        supply=dc_bound,
        regulators=regulator_screen(d["supply_audit"], dc_bound),
        power=rows,
        status="UNKNOWN",
        qualified=False,
        measured=False,
        production=False,
        limits=[
            "DS5319 Rev 20 tables 6,7,9,13,14,37. No rated concurrent application upper current.",
            "Static interval is conditional on all feed-return pairs over the 75 C conductance model and DC demand domains. VBAT and external GPIO activity excluded.",
            "Mixed hot pressure is retained. Same-state rail-side reconstruction is an electrical work balance, not another thermal solution.",
            "GPIO split uses the CMOS 8 mA and 0.4 V assumption at the pad. Signal copper, package and receiver loss are unresolved.",
            "Transient, mesh and convection limits unknown.",
        ],
        sources=[ST, TI],
    )


def mutate(d, dc, modes):
    checks = []
    for idx, path, bad in [
        (0, "supply_audit.domains.0.feed.1", "missing"),
        (0, "supply_audit.regulation.limits.loaded_ground_max_ua", 2000),
        (0, "supply_audit.checks.actual_active_upper_ma", 150.0),
        (1, "domains.domains.0.interval_mv.1", 0),
        (1, "domains.domains.0.critical.0", "VIN"),
        (1, "domains.max_vcc_mv", 0),
        (1, "residual_a", -1),
        (2, "scenarios.1.conditions.loads.0.amps", 0),
        (2, "scenarios.1.runs.0.solved.copper_w", 0),
        (2, "scenarios.0.runs.0.solved.thermal_margin_k", 0),
        (2, "scenarios.2.runs.0.solved.ok", True),
        (2, "scenarios.1.runs.0.solved.terminals.8.actual_v", 3.3),
        (2, "scenarios.1.runs.0.solved.balance_w", 1),
        (2, "scenarios.1.runs.0.solved.board", "stale"),
        (2, "scenarios.1.runs.0.solved.converged", False),
        (2, "scenarios.1.runs.0.solved.qualified", True),
    ]:
        objects = [d, dc, modes]
        obj = objects[idx] = deepcopy(objects[idx])
        *keys, leaf = path.split(".")
        for key in keys:
            obj = obj[int(key) if type(obj) is list else key]
        if isinstance(obj, list):
            leaf = int(leaf)
        if isinstance(bad, bool):
            bad = not obj[leaf]
        require(obj[leaf] != bad, "ineffective fault")
        obj[leaf] = bad
        try:
            review(*objects)
        except (ValueError, KeyError) as e:
            checks.append(dict(path=path, message=str(e)))
        else:
            raise ValueError("undetected change " + path)
    return checks


def audit(package, dc_path, modes_path):
    d, dc, modes, trace = bind(package, dc_path, modes_path)
    r = review(d, dc, modes)
    r.update(trace, mutations=mutate(d, dc, modes))
    return json.loads(json.dumps(r, allow_nan=False))


def main():
    parser = ArgumentParser()
    for k in ("package", "dc", "modes", "out"):
        parser.add_argument("--" + k, required=True, type=Path)
    a = parser.parse_args()
    report = audit(a.package, a.dc, a.modes)
    with a.out.open("x", encoding="utf-8") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")
    print(
        report["revision"],
        len(report["mutations"]),
        report["supply"]["domains"]["vdd_or_ground_upper_mv"],
    )


if __name__ == "__main__":
    main()
