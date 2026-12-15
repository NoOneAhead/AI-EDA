"""Independent package revision, cabinet of original references, DC and process boundaries.
A matched replay may have open, conditional or failed requirements.
"""

import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import xml.etree.ElementTree as ET

import bga_parts_036 as base
import cam_022
from bga_loads_045 import actual_paths, scenario
from delivery_042 import (
    read,
    verified,
    save,
    require,
    match,
    unique,
    digest,
    partition,
    AuditError,
)


def stamp(obj):
    return hashlib.sha256(
        json.dumps(
            obj,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def source_review(e, library, oracle, vendor):
    record = library["parts"]
    mc = library["interfaces"]["mcu"]
    paths = e["documents"]
    proof = {}
    for code, item in paths.items():
        require(item["url"].startswith("https://") and item["locator"], "SOURCE", code)
        state = "declared_public_source"
        if item["sha256"]:
            match(len(item["sha256"]), 64, "DIGEST", code)
            if vendor:
                require(Path(item["file"]).name == item["file"], "FILENAME", code)
                match(digest(vendor / item["file"]), item["sha256"], "VENDOR", code)
                state = "local_digest_match"
        proof[code] = state
    if vendor:
        root = ET.parse(vendor / paths["mcu_xml"]["file"]).getroot()
        match(
            (root.get("Package"), root.get("RefName")),
            ("UFBGA144", "STM32F413Z(G-H)Jx"),
            "ST_PACKAGE",
            "Mcu",
        )
        official = unique(
            (p.get("Position"), p.get("Name")) for p in root.findall("{*}Pin")
        )
        match(official, {k: v[2] for k, v in oracle.items()}, "ST_PINS", "all")
    for pin, fields in oracle.items():
        row = "ABCDEFGHJKLM".index(pin[0])
        column = int(pin[1:]) - 1
        match(
            fields,
            [800 * column - 4400, 4400 - 800 * row, mc["balls"][pin]["name"]],
            "ARRAY",
            pin,
        )
    match(
        (mc["mpn"], mc["ball_count"], mc["flash_kib"], mc["pitch_um"]),
        (base.MCU, 144, 1536, 800),
        "MCU",
        "order",
    )
    match(
        (e["mcu"]["mpn"], e["mcu"]["usb_domain_ports"], e["mcu"]["stencil_um"]),
        (base.MCU, ["PA11", "PA12"], [100, 125]),
        "SPEC",
        base.MCU,
    )
    match(
        mc["package"]["source"]["pin_sha256"],
        paths["mcu_xml"]["sha256"],
        "PACKAGE_SOURCE",
        "STM32",
    )
    match(
        mc["package"]["source"]["af_sha256"],
        paths["gpio_xml"]["sha256"],
        "MUX_SOURCE",
        "STM32",
    )
    match(mc["package"]["source"]["ref"], paths["mcu"]["url"], "DATA_SHEET", "STM32")
    ldo = record[base.LDO]
    match(
        (ldo["source"], ldo["source_sha256"]),
        (paths["regulator"]["url"], paths["regulator"]["sha256"]),
        "DATA_SHEET",
        base.LDO,
    )
    match(
        (
            ldo["limits"]["input_v"],
            ldo["limits"]["rated_ma"],
            ldo["limits"]["dropout_max_v"],
            ldo["limits"]["output_tolerance"],
        ),
        ([1.45, 5.5], 500, 0.238, 0.015),
        "LDO_RATING",
        base.LDO,
    )
    match(
        (
            record[base.CAP]["source"],
            record[base.CAP]["parameters"],
            record[base.CAP]["height_um"],
            record[base.CAP]["limits"]["rated_v"],
        ),
        (paths["kemet"]["url"], dict(c_f=1e-7, tolerance_pct=10), 880, 50),
        "CAPACITOR",
        base.CAP,
    )
    r = record[base.PULL]
    match(
        (
            r["source"],
            r["parameters"],
            r["limits"]["rated_w_70c"],
            r["limits"]["rated_v"],
        ),
        (
            paths["resistor"]["url"],
            dict(r_ohm=4700, tolerance_pct=1, tcr_ppm_per_k=100),
            0.125,
            150,
        ),
        "RESISTOR",
        base.PULL,
    )
    for n, m in base.HEADER.items():
        f = record[m]
        match(
            (f["land_sha256"], f["rating_sha256"], f["parameters"]["pitch_um"]),
            (paths["tsm_land"]["sha256"], paths["tsm_catalog"]["sha256"], 2540),
            "TSM",
            m,
        )
        match(
            f["pads_um"],
            [
                [(n - 1 - 2 * i) * 1270, 1460 * (-1) ** (i + 1), 1270, 3430]
                for i in range(n)
            ],
            "TSM_LAND",
            m,
        )
    tdk = {}
    for m, c, v, r1, r2 in (
        (base.VCAP, 2200000, 16, 0.0049, 0.045),
        (base.LOCAL, 1000000, 25, 0.0073, 0.5),
        (base.BULK, 4700000, 25, 0.0028, 0.106),
    ):
        item = e["tdk_models"][m]
        match(
            (
                item["c1_pf"],
                item["rated_v"],
                item["r1_ohm"],
                item["r2_gohm"],
                item["l1_nh"],
                item["esr_max_ohm"],
                item["biased_min_uf"],
            ),
            (c, v, r1, r2, 0.480, None, None),
            "TDK_ECM",
            m,
        )
        require(item["url"].endswith("/" + m.lower() + ".pdf"), "TDK_SOURCE", m)
        entry = record[m]
        match(
            (
                entry["parameters"]["tolerance_pct"],
                entry["limits"]["rated_v"],
                entry["height_um"],
            ),
            (10, v, 1450),
            "TDK_RATING",
            m,
        )
        require(abs(entry["parameters"]["c_f"] * 1e12 - c) < 1e-6, "TDK_VALUE", m)
        tdk[m] = dict(
            simple_series_resonance_hz=1
            / (2 * math.pi * math.sqrt(c * 1e-12 * 0.480e-9)),
            model_r1_ohm=r1,
            nominal_uf=c / 1e6,
            dc_bias_min_uf=None,
            guaranteed_esr_max_ohm=None,
            no_bias_temperature_tolerance_sensitivity_uf=c / 1e6 * 0.9 * 0.85,
        )
    return dict(
        sources=proof,
        tdk=tdk,
        pin_count=len(oracle),
        scope="Documented nominal geometry and order code only. No lot traceability, rating extension or stock claim.",
    )


def revision(old, new, lib, reg, ledger, card):
    a, b = old["solution"], new["solution"]
    match(
        (old["schematic"], old["mux"], old["decoupling"]),
        (new["schematic"], new["mux"], new["decoupling"]),
        "LOGIC",
        "revisions",
    )
    match(a["routes"], b["routes"], "ROUTES", "revisions")
    match(
        {k: v for k, v in a["board"].items() if k != "parts"},
        {k: v for k, v in b["board"].items() if k != "parts"},
        "STACK",
        "rule change",
    )
    x, y = [unique((p["id"], p) for p in s["board"]["parts"]) for s in (a, b)]
    match(set(x), set(y), "REFS", "revisions")
    match(
        {k: v["mpn"] for k, v in ledger["parts"].items()},
        old["schematic"]["bom"],
        "BOM",
        "legacy ledger",
    )
    only = [ref for ref in x if x[ref] != y[ref]]
    require(len(only) == 1, "CHANGE", only)
    ref = only[0]
    require(
        "library_discrepancies" in ledger["parts"][ref], "HISTORY", "stored discrepancy"
    )
    before = x[ref]
    after = y[ref]
    m = after["mpn"]
    match(m, base.LDO, "PART", "regulator")
    match(
        {k: v for k, v in before.items() if k != "package"},
        {k: v for k, v in after.items() if k != "package"},
        "LDO_BIND",
        ref,
    )
    require(before.get("package") is None, "OLD_SHADOW", ref)
    pkg = after["package"]
    prior = lib[m]
    name = pkg["source"]["footprint_revision"]
    match(new["package_revisions"], {m: name}, "UNDECLARED", m)
    row = reg["entries"][m][name]
    match(
        (stamp(prior), stamp(pkg), card["source_sha256"]),
        (row["base_sha256"], row["package_sha256"], row["source_sha256"]),
        "DIGEST",
        m,
    )
    match(
        (
            row["court_um"],
            row["stencil_example_um"],
            row["mask_max_um"],
            row["rendered_corner_um"],
            row["pad_corner_nominal_um"],
        ),
        (400, 125, 70, 0, 50),
        "PROCESS_DATA",
        name,
    )
    match(
        (pkg["kind"], pkg["body"], pkg["height"], pkg["court"], pkg["tolerance"]),
        ("DBV0005A", [3000, 3050], 1450, 400, 50),
        "PACKAGE",
        m,
    )
    margin = [
        sz
        + 2 * (pkg["court"] + pkg["tolerance"])
        - p
        - 2 * (prior["court"] + prior["tolerance"])
        for sz, p in zip(pkg["body"], prior["body"], strict=True)
    ]
    require(min(margin) >= 0, "COURTYARD", name)
    for i, (old_pin, new_pin) in enumerate(
        zip(prior["sites"], pkg["sites"], strict=True)
    ):
        match((old_pin[0], old_pin[3]), (new_pin[0], new_pin[3]), "PLACEMENT", i)
        p = prior["lands"][old_pin[4]]
        q = pkg["lands"][new_pin[4]]
        match(
            (p["size"], q["size"], p["mask"], q["mask"], p["paste"], q["paste"]),
            (
                [1100, 600],
                [1100, 600],
                [1170, 670],
                [1200, 700],
                [1080, 580],
                [1100, 600],
            ),
            "LAND",
            i,
        )
        match(new_pin[1], card["functions"][i], "PHYSICAL_PIN", i)
    return dict(
        part=ref,
        mpn=m,
        previous=prior["kind"],
        revision=name,
        package_sha256=stamp(pkg),
        board_keys=[old["key"], new["key"]],
        additional_courtyard_span_um=margin,
        route_changes=False,
        cold_routes_equal=True,
        history=ledger["parts"][ref]["library_discrepancies"],
    )


def masks(tech):
    p = tech["policy"]
    match(
        (p["registration"], p["etch"], p["mask_bridge"]), (20, 1, 80), "PROCESS", "ML"
    )
    rows = []
    for n, gap, x, y in (("DBV5", 35, 1080, 580), ("DBV0005A", 50, 1100, 600)):
        shift = p["registration"]
        etch = p["etch"]
        exact = x * y
        round_area = 1100 * 600 - (4 - math.pi) * 50**2
        margin = 70 - gap - shift - etch
        rows.append(
            dict(
                package=n,
                expansion_um=gap,
                mask_web_um=950 - 600 - 2 * gap,
                mask_web_margin_um=950 - 600 - 2 * gap - p["mask_bridge"],
                exposure_min_um=gap - shift - etch,
                mask_to_70um_margin_registration_only=70 - gap - shift,
                mask_to_70um_margin_with_etch=margin,
                combined_sensitivity="FAIL" if margin < 0 else "IN_RANGE",
                paste_to_copper_fraction=exact / (1100 * 600),
                area_release_ratio_at_125um=exact / (2 * (x + y) * 125),
                paste_volume_per_pad_mm3_at_125um=exact * 125 * 1e-9,
                vs_r50_aperture_fraction=exact / round_area - 1,
            )
        )
    return dict(
        variants=rows,
        stencil_intersection_um=[125, 125],
        candidate_thickness_um=125,
        bga_aperture_area_ratio=0.400 / (4 * 0.125),
        bga_nominal_mask_web_um=800 - 550,
        bga_mask_web_margin_um=800 - 550 - p["mask_bridge"],
        vendor_scope="Examples. TI R50 typ versus rectangular artwork, ST 100..125 um. No stencil thickness or registration process approval.",
        registration_scope="Independent per-edge shift of 20 um and additional 1 um per-edge etch sensitivity. Not a fabrication tolerance guarantee.",
        process_qualified=False,
    )


def load_summary(raw, source, design):
    require(raw["measured"] is False and raw["qualified"] is False, "CLAIM", "PI")
    match(raw["input_sha256"], digest(source), "PI_INPUT", "input digest")
    match(raw["board"], design["key"], "PI_KEY", "input")
    match(raw["pins"], actual_paths(design), "EXTERNAL_LOAD", "pins")
    match(
        [x["per_gpio_ma"] for x in raw["cases"]],
        [0, 4, 8, None],
        "CASES",
        "all rows required",
    )
    results = []
    for row in raw["cases"]:
        ma = row["per_gpio_ma"]
        heat = row["thermal"]
        label = (
            "absolute_limit_only"
            if ma is None
            else ("high_z_exclusion" if not ma else "external_gpio_current")
        )
        if ma is None:
            conditions, domains, removed = (
                design["sensitivity_conditions"],
                design["sensitivity_domains"],
                0,
            )
        else:
            conditions, domains, removed = scenario(design, ma)
        match(
            (row["conditions"], row["external_load_w"]),
            (conditions, removed),
            "PI_CONDITIONS",
            label,
        )
        require(
            heat["board"] == design["key"]
            and heat["converged"]
            and abs(heat["balance_w"]) < 1e-6
            and not heat["qualified"]
            and not heat["measured"],
            "HEAT",
            label,
        )
        boundary = conditions["max_rise_c"] - heat["max_rise_k"]
        match(boundary, row["peak_margin_k"], "HEAT_MARGIN", label)
        require(
            abs(heat["hotspot"][2] - heat["max_rise_k"] - conditions["ambient_c"])
            < 1e-6,
            "HOTSPOT",
            label,
        )
        dc = []
        for case in row["envelopes"]:
            d = case["dc"]
            match(
                (d["copper_c"], d["pitch_um"], d["plane_refinement"], d["board"]),
                (75, 500, case["factor"], design["key"]),
                "DC_MODEL",
                label,
            )
            names = {a["name"]: a["nominal_v"] for a in domains}
            records = unique((c["name"], c) for c in d["domains"])
            match(set(records), set(names), "DC_DOMAINS", label)
            for k, v in records.items():
                require(
                    abs(v["max_abs_mv"] + v["margin_mv"] - 20 * names[k]) < 1e-6,
                    "DC_LIMIT",
                    k,
                )
            require(
                abs(d["min_margin_mv"] - min(c["margin_mv"] for c in records.values()))
                < 1e-6
                and all(v["residual_a"] < 1e-7 for v in d["conductors"].values()),
                "RESIDUAL",
                label,
            )
            dc.append(
                dict(
                    factor=case["factor"],
                    minimum_margin_mv=d["min_margin_mv"],
                    worst=d["worst"],
                    drops_mv={k: r["max_abs_mv"] for k, r in records.items()},
                )
            )
        match([d["factor"] for d in dc], [4, 5] if ma == 8 else [4], "MESH", ma)
        power = math.fsum(
            v for n, v in conditions["watts"].items() if n.startswith("UR.")
        )
        results.append(
            dict(
                kind=label,
                per_output_ma=ma,
                removed_w=removed,
                regulator_w=power,
                junction_unknown=True,
                reference_only_dbv_rise_k=dict(evm=100.8 * power, jedec=231.1 * power),
                dc=dc,
                hotspot=heat["hotspot"],
                rise_k=heat["max_rise_k"],
                thermal_margin_k=boundary,
                thermal_screen=heat["status"],
                balance_w=heat["balance_w"],
                iterations=heat["iterations"],
            )
        )
    return dict(
        board=raw["board"],
        engine_sha256=raw["engine_sha256"],
        loads=raw["pins"],
        cases=results,
        results_for_this_copper_only=True,
        no_qualification=True,
    )


def timing(design):
    sel = design["selected"]
    clk = sel["clock"]
    match(clk["source"], "HSI", "CLOCK", "HSI")
    sys = 16e6 / clk["m"] * clk["n"] / (clk["p"] * clk["ahb"])
    clocks = [sys / clk["apb2"] / clk["spi1_div"], sys / clk["apb1"] / clk["spi2_div"]]
    match((sys, clocks), (80e6, [2e7, 2e7]), "PLL", "target")
    match(sel["spi_hz"], clocks, "RATE", "both")
    low, high = 0.96 * clocks[0], 1.04 * clocks[0]
    match(sel["spi_sensitivity_hz"], [low, high], "HSI", "clock")
    return dict(
        source="HSI",
        nominal_hz=clocks,
        hsi_sensitivity_hz=[low, high],
        headroom_to_spi_master_limits_hz=[50e6 - high, 25e6 - high],
        margin_to_20mhz_at_low_hz=low - 2e7,
        ideal_half_ns=5e8 / high,
        roundtrip_window_ns_if_50pct=5e8 / high - 2.5,
        master_input_hold_min_ns=5,
        master_valid_max_ns=3,
        reference_load_pf=30,
        spi_geometry=design["spi_risk"],
        swd_and_uart="pin coverage only",
        missing=[
            "HSI with active PLL and actual voltage range",
            "Peripherals, load, clock accuracy and baud rate",
            "Clock duty, cable and header delay, reflections, hold and setup at both endpoints.",
        ],
        proof="Nominal divider only. Low-side sensitivity misses 20 MHz if interpreted as a minimum.",
    )


def requirements(lib, d, review):
    owners = partition(d["schematic"]["nets"], d["schematic"]["nc"])
    shunt = math.fsum(
        lib["parts"][m]["parameters"]["c_f"]
        for ref, m in d["schematic"]["bom"].items()
        if m in {base.CAP, base.LOCAL, base.BULK}
        and {owners[ref + ".1"], owners[ref + ".2"]} == {"V33", "GND"}
    )
    vmin = 3.3 * (1 - 0.015 - 0.02)
    vmax = 3.3 * 1.015
    return dict(
        nominal_v33_uf=shunt * 1e6,
        upper_no_bias_sensitivity_uf=shunt * 1e6 * 1.1 * 1.15,
        input_min_at_2pct_drop_v=4.75 - 0.02 * 5,
        input_to_recommended_max_margin_v=5.5 - 5.25,
        ldo_headroom_after_allowances_v=(4.75 - 0.02 * 5) - vmax - 0.238,
        nominal_domain_v_sensitivity=[vmin, vmax],
        margin_to_spi_supply_v=[vmin - 3.0, 3.6 - vmax],
        effective_minimum_uf=None,
        bulk_no_bias_min_uf=4.7 * 0.9 * 0.85,
        bulk_additional_retention_needed_for_1uf=1 / (4.7 * 0.9 * 0.85),
        vcap_esr_lt_ohm=2,
        vcap_max_esr_guaranteed=False,
        two_nss_load_ma=2 * vmax / (4700 * 0.99 * 0.994) * 1000,
        power_per_pull_up_mw=vmax**2 / (4700 * 0.99 * 0.994) * 1e3,
        input_load_qualified=False,
        decouplers=review["decouplers"],
        vcap_geometry_um=review["regulator_output_centerlines"],
    )


def faults(design, lib, oracle, art, audit):
    tests = {}

    def fail(name, fn):
        try:
            fn()
        except (ValueError, KeyError, AuditError) as exc:
            tests[name] = getattr(exc, "code", str(exc)[:110])
            return
        raise RuntimeError("undetected " + name)

    for name, loc, k, value in [
        ("remove_revision", (), "package_revisions", {}),
        ("bogus_revision", ("package_revisions",), base.LDO, "bogus"),
        ("bad_mux", ("mux", "GPIO15"), "pin", "PA10"),
        ("version_mismatch", ("package_revisions",), base.LDO, ""),
        ("thermometer_claim", (), "measured", True),
        ("supply_nominal", ("selected",), "input_v", [5.0, 5.0]),
    ]:
        edit = deepcopy(design)
        node = edit
        for p in loc:
            node = node[p]
        node[k] = value
        fail(name, lambda: base.inspect(edit, lib, oracle))
    for name, loc, k, value in [
        ("stencil", ("lands", "1"), "paste", [1080, 580]),
        ("mask", ("lands", "5"), "mask", [1170, 670]),
        ("role", ("sites", 2), 2, "signal"),
        ("source", ("source",), "footprint_revision", "outdated"),
        ("reversed", ("sites", 4), 3, [-1300, 950]),
        ("court", (), "court", 200),
    ]:
        edit = deepcopy(design)
        node = next(
            p["package"]
            for p in edit["solution"]["board"]["parts"]
            if p["mpn"] == base.LDO
        )
        for p in loc:
            node = node[p]
        node[k] = value
        fail(name, lambda: base.inspect(edit, lib, oracle))
    if art:
        for name, change in [
            ("drop_stress", lambda z: z["cases"].pop()),
            (
                "small_supply_drop",
                lambda z: z["cases"][2]["envelopes"][0]["dc"]["domains"][0].update(
                    max_abs_mv=0
                ),
            ),
            ("ignore_ground", lambda z: z["pins"][0].update(return_pin="U1.D2")),
            ("omit_io_load", lambda z: z["cases"][2]["conditions"]["loads"].pop()),
            (
                "temperature_mask",
                lambda z: z["cases"][-1]["thermal"].update(max_rise_k=20),
            ),
            (
                "nonconverged",
                lambda z: z["cases"][2]["thermal"].update(converged=False),
            ),
            ("loss_balance", lambda z: z["cases"][2]["thermal"].update(balance_w=1)),
        ]:
            edit = deepcopy(art)
            change(edit)
            fail(name, lambda: audit(edit))
    return tests


def compare(args):
    lib = verified(Path("library/bga/parts.json"))
    oracle = read(Path("knowledge/data22/oracle-STM32F413ZHJ6.json"))
    match(
        digest(Path("knowledge/data22/oracle-STM32F413ZHJ6.json")),
        base.PIN_REF,
        "ORACLE",
        "digest",
    )
    evidence = read(args.evidence)
    older = read(args.legacy)
    new = read(args.revised)
    ledger = read(args.ledger)
    match(
        (ledger["public"]["id"], ledger["counts"]["parts"], ledger["counts"]["mpns"]),
        (9, 38, 11),
        "CASE",
        "historical",
    )
    hdi = verified(base.HDI)
    reg = verified(base.HDI.with_name("revisions.json"))
    match(reg["schema"], "PackageRevisions/1", "SCHEMA", "revisions")
    source = source_review(evidence, lib, oracle, args.vendor)
    change = revision(older, new, hdi, reg, ledger, lib["parts"][base.LDO])
    manifests = []
    cam = {}
    for f, d in ((args.legacy_cam, older), (args.revised_cam, new)):
        files = read(f / "manifest.json")
        manifests.append(files)
        tech = read(f / "process.json")
        m = d["solution"]
        match(
            (tech["key"], tech["review_only"], tech["process"]),
            (d["key"], True, "ML"),
            "CAM_PROCESS",
            f,
        )
        match(
            tech["policy"],
            verified(Path("library/hdi/index.json"))["entries"]["ML"],
            "ML",
            f,
        )
        match(
            set(tech["fixture"]), {"GND", "V33", "VCAP1", "VCAP2", "VIN"}, "PROBES", f
        )
        cam[d["key"]] = cam_022.verify(f, m["board"], m["routes"], hdi)
        check = base.inspect(d, lib, oracle)
        require(
            check["components"] == 38 and check["decouplers"] == 20, "COVERAGE", "BGA"
        )
    match(manifests[0], ledger["files"], "LEGACY_CAM", "historical file hashes")
    match(set(manifests[0]), set(manifests[1]), "CAM_FILES", "set")
    changed = sorted(k for k, v in manifests[1].items() if manifests[0][k] != v)
    match(
        changed,
        ["Mask1.gbr", "Paste1.gbr", "process.json"],
        "CAM_DELTA",
        "allowed differences",
    )
    raw = read(args.loads) if args.loads else None

    def audit(artifact):
        path = args.legacy if artifact["board"] == older["key"] else args.revised
        return load_summary(artifact, path, older if path == args.legacy else new)

    report = dict(
        review="MATCH",
        qualified=False,
        measured=False,
        production=False,
        engineering="UNKNOWN",
        key=new["key"],
        legacy_sha256=digest(args.legacy),
        revised_sha256=digest(args.revised),
        ledger_sha256=digest(args.ledger),
        evidence_sha256=digest(args.evidence),
        revision=change,
        cam=cam,
        changed_cam=changed,
        assembly=masks(tech),
        signals=timing(new),
        source_review=source,
        power=check["domain_cases"],
        pins=actual_paths(new),
        limits=requirements(lib, new, check),
        part_counts=dict(Counter(new["schematic"]["bom"].values())),
        physics=audit(raw) if raw else None,
        remaining=[
            "Static DC under declared excitation and return bounds only. No operating guarantee across loads.",
            "Absolute USB sensitivity is separate from the assumed GPIO load. Actual idle and dynamic currents unknown.",
            "No guaranteed VCAP ESR over operating range or effective bypass C under bias.",
            "Power-up ordering, regulator dynamics, return paths, clocks at pins and thermal contact remain open.",
            "Fixture geometry only. VCAP ports are for open passive review. Actual probing is not validated.",
            "The mask + etch sensitivity exceeds the drawing example by 1 um. Rounded stencil corners, placement tolerance and real process capability unresolved.",
            "No purchase, manufacturing, testing, physical articles or production authorization.",
        ],
    )
    if args.faults:
        report["mutations"] = faults(new, lib, oracle, raw, audit)
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("legacy", "revised", "legacy-cam", "revised-cam", "out"):
        cli.add_argument("--" + key, type=Path, required=True)
    cli.add_argument(
        "--ledger", type=Path, default=Path("output/v0.42.0/delivery/ledger-003.json")
    )
    cli.add_argument("--loads", type=Path)
    cli.add_argument("--vendor", type=Path)
    cli.add_argument(
        "--evidence",
        type=Path,
        default=Path(__file__).with_name("bga_evidence_045.json"),
    )
    cli.add_argument("--faults", action="store_true")
    args = cli.parse_args()
    report = compare(args)
    save(args.out, report)
    print(
        json.dumps(
            dict(
                review=report["review"],
                changed_cam=report["changed_cam"],
                loads=bool(report["physics"]),
                mpns=len(report["part_counts"]),
                mutations=len(report.get("mutations", {})),
                engineering=report["engineering"],
            )
        )
    )


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError,
        AuditError,
        KeyError,
        TypeError,
        OSError,
        AssertionError,
    ) as exc:
        print(json.dumps(dict(review="FAIL", reason=str(exc)), ensure_ascii=False))
        raise SystemExit(1)
