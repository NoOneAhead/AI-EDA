"""Audit HDI design/solution files and blocked reviews without manufacturing assumptions."""

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path

import delivery_042 as dt
from delivery_042 import digest, read, verified, require, match, unique, AuditError
from copper_graph_042 import copper_graph

THERMAL = Path("library/thermal_parts/parts.json")
PUBLIC = Path("examples/acceptance/public.json")
ADAPTERS = ("analog_capture", "can485_design", "precision_adc")


def libraries(engine, thermal, bom, out, *, library=dt.LIB):
    root = library / dt.ENGINES[engine] / "parts.json"
    main = verified(root)
    paths = {}
    cards = {}

    def add(path, source, keys):
        for key in keys:
            record = source["parts"][key]
            match(cards.setdefault(key, record), record, "CONFLICTING_RECORD", key)
            paths.setdefault(key, path)

    def include(path, source):
        add(path, source, source["parts"])
        for slug, names in source["interfaces"].get("imports", {}).items():
            require(
                slug in ("analog", "ddr", "can485"), "CARD_IMPORT", slug, "UNSUPPORTED"
            )
            needed = [mpn for mpn in names if mpn in bom.values()]
            if needed:
                dep = library / slug / "parts.json"
                add(dep, verified(dep), needed)

    include(root, main)
    if engine in ("analog_capture", "can485_design") and set(bom.values()) - set(cards):
        include(thermal, verified(thermal))
    for mpn, count in Counter(bom.values()).items():
        require(mpn in cards, "CARD_MISSING", mpn)
        card = cards[mpn]
        dt.evidence(
            out,
            mpn,
            paths[mpn],
            card["source"],
            card.get("scope"),
            locator=card.get("locator"),
            maker=card["maker"],
            parameters=card.get("parameters"),
            limits=card.get("limits"),
            quantity=count,
            refs=sorted(x for x, m in bom.items() if m == mpn),
        )
    return dict(main, parts=cards)


def normalize_land(land):
    require(
        not land.get("extra_copper_um")
        and not land.get("vip_um")
        and not any(land.get("pth_um", [])),
        "COMPLEX_COPPER",
        "land",
        "UNSUPPORTED",
    )
    return dict(
        size=land["size"],
        rect=land["rect"],
        mask=land["mask"],
        smd=land.get("smd", False),
        paste=land["paste"],
        paste_offsets=land.get("paste_offsets"),
        paste_windows_um=land.get("paste_windows_um", []),
    )


def requested(req, board):
    originals = unique((a["id"], a) for a in req["parts"])
    actual = unique((a["id"], a) for a in board["parts"])
    match(set(originals), set(actual), "REQUEST_REF", "parts")
    for k, v in req.items():
        if k == "parts":
            continue
        if k == "rules":
            match({key: board[k][key] for key in v}, v, "RULES", "request")
        elif k == "probes":
            require(set(v) <= set(board["probes"]), "PROBES", "request")
        else:
            match(board.get(k, [] if k == "mounts" else None), v, "BOARD_INPUT", k)
    for ref, a in originals.items():
        b = actual[ref]
        match((a["mpn"], a["bind"]), (b["mpn"], b["bind"]), "REQUEST_BIND", ref)
        for field in ("at", "rot", "bottom"):
            if field in a:
                match(a[field], b[field], "FROZEN_PLACEMENT", ref)
        package = a.get("package")
        match(bool(b.get("package")), bool(package), "REQUEST_PACKAGE", ref)
        if package:
            for k, v in package.items():
                if k == "lands":
                    match(
                        {s: normalize_land(g) for s, g in v.items()},
                        {s: normalize_land(g) for s, g in b["package"][k].items()},
                        "REQUEST_LANDS",
                        ref,
                    )
                else:
                    match(v, b["package"][k], "REQUEST_GEOMETRY", ref)
    return actual


def check_package(out, part, card, pkg, external):
    ref = part["id"]
    term = dt.hdi_card(card, pkg, ref, external)
    place = dict(
        angle=part["rot"], face="B" if part["bottom"] else "T", at_um=part["at"]
    )
    item = dict(placement=place, mpn=part["mpn"], package=pkg["kind"], pins={})
    sites = unique((s, (fn, role, xy, g)) for s, fn, role, xy, g in pkg["sites"])
    match(set(sites), set(term), "SITE_SET", ref)
    require(set(part["bind"]) <= set(sites), "BIND_SET", ref)
    if external:
        item["discrepancies"] = {}
        item["library_footprint"] = dict(
            file=out["hdi"]["file"], sha256=out["hdi"]["sha256"], source=pkg["source"]
        )
        for name, field in [
            ("height", "height_um"),
            ("body", "body_um"),
            ("kind", "package"),
        ]:
            if pkg[name] != card[field]:
                item["discrepancies"][name] = dict(
                    in_library=pkg[name], in_card=card[field]
                )
        item["height_margin_um"] = pkg["height"] - card["height_um"]
    else:
        match(pkg["height"], card["height_um"], "HEIGHT", ref)
    for slot, (function, role, xy, g) in sites.items():
        key = f"{ref}.{slot}"
        label, name, base, orig, want = term[slot]
        land = normalize_land(pkg["lands"][g])
        match(
            (xy, land["size"], land["rect"]),
            (orig, want["size"], want["rect"]),
            "PAD",
            key,
        )
        net = part["bind"].get(slot)
        require(net is None or bool(net), "EMPTY_NET", key)
        if external:
            if (function, land) != (name, normalize_land(want)):
                item["discrepancies"][slot] = dict(
                    in_library=[function, land], in_card=[name, normalize_land(want)]
                )
            require(
                (base == "nc") == (role == "nc") and (role == "nc") == (net is None),
                "NC",
                key,
            )
        else:
            composite = card.get("composite", {}).get(slot, {})
            if composite:
                require(
                    not composite.get("extra_copper_um"),
                    "EXTRA_COPPER",
                    key,
                    "UNSUPPORTED",
                )
                want.update(
                    paste=[0, 0],
                    paste_offsets=[],
                    paste_windows_um=composite["paste_windows_um"],
                )
            match((function, land), (name, normalize_land(want)), "LAND", key)
            dt.signal_role(base, role, net, key)
        dt.terminal(
            item,
            slot,
            label,
            function,
            role,
            xy,
            land["size"],
            net,
            card_role=base,
            land=land,
        )
    if item.get("discrepancies"):
        out["unknown"].append(
            ref + ": footprint/record differences. See discrepancies."
        )
    return item


def bind(data, state, out, thermal, engine, *, library=dt.LIB):
    board = state["board"]
    schematic = data["schematic"]
    bom = schematic["bom"]
    pins = dt.partition(schematic["nets"], schematic["nc"])
    parts = requested(data["request"]["board"], board)
    match({ref: a["mpn"] for ref, a in parts.items()}, bom, "BOM", "schematic")
    path = library / "hdi/parts23.json"
    lib = verified(path)
    out["hdi"] = dict(file=path.as_posix(), sha256=digest(path))
    book = libraries(engine, thermal, bom, out, library=library)
    for ref, a in parts.items():
        pkg = a.get("package") or lib[a["mpn"]]
        out["parts"][ref] = check_package(
            out, a, book["parts"][a["mpn"]], pkg, not a.get("package")
        )
    mapped = unique(
        (ref + "." + s, pin["net"])
        for ref, part in out["parts"].items()
        for s, pin in part["pins"].items()
    )
    match(mapped, pins, "PIN_OWNER", "board vs schematic")
    out["counts"] = dict(
        parts=len(parts),
        mpns=len(out["evidence"]),
        terminals=len(mapped),
        nc=sum(x is None for x in mapped.values()),
        nets=len(schematic["nets"]),
    )
    out["binding"] = out["identity"] = "PASS"
    out["footprint"] = (
        "UNKNOWN"
        if any(a.get("discrepancies") for a in out["parts"].values())
        else "PASS"
    )
    if engine == "can485_design":
        termination = book["interfaces"]["termination"]
        name = termination["accessory"]
        count = sum(a == termination["resistor"] for a in bom.values())
        match(
            (schematic["accessory"], schematic["accessory_count"]),
            (name, count),
            "SHUNT",
            "accessory",
        )
        out["accessory"] = dict(
            mpn=name,
            quantity=count,
            record=book["accessories"][name],
            installed_on_pcb=False,
        )
    if engine == "precision_adc":
        from precision_parts_037 import topology

        out["circuit"] = topology(schematic, book)
    elif engine == "can485_design" and "conversion" not in data:
        from transceivers_033 import topology

        out["circuit"] = topology(schematic, book)
    elif engine == "analog_capture" and data.get("adc_mpn") != "ADS7866IDBVR":
        from analog_parts_035 import topology, evaluate_rc

        setup = book["interfaces"]["filter"]
        choices = [
            x["mpn"]
            for x in setup["resistors"]
            for c in setup["capacitors"]
            if c["mpn"] in bom.values()
            and evaluate_rc(
                book["parts"][x["mpn"]], book["parts"][c["mpn"]], native=False
            )["min_margin_db"]
            >= 0
        ]
        out["circuit"] = topology(schematic, book, choices)
    else:
        from thermal_parts_042 import assembly

        out["circuit"] = assembly(data, book)
    if "circuit" in out:
        out["topology"] = "PASS"
    return lib


def process(state, out, project, contract):
    b = state["board"]
    drill, finished, _ = b["through_um"]
    require(
        len(b["dielectric"]) + 1 == len(b["copper"])
        and min(b["copper"] + b["dielectric"]) > 0,
        "STACK",
        "copper/dielectric",
    )
    out["board"] = dict(
        size_um=b["size"],
        layers=len(b["copper"]),
        copper_um=b["copper"],
        dielectric_um=b["dielectric"],
        planes=b["planes"],
        rules_um=dict(line=b["line"], gap=b["gap"], drill=drill, finished=finished),
    )
    if project is None:
        out["unknown"].append("Physical contract not selected.")
        return
    src = read(contract)
    fixture = next((a for a in src["projects"] if a["id"] == project), None)
    require(fixture is not None, "NO_SCOPE", "public project", "UNSUPPORTED")
    match(
        (b["size"], len(b["copper"])),
        (list(map(dt.mm, fixture["size_mm"])), fixture["layers"]),
        "OUTLINE",
        "public",
    )
    out["contract"] = dict(
        sha256=digest(contract),
        project=fixture["id"],
        requirement=fixture["requirement"],
        match="User-selected outer dimensions and process. No natural language binding proof.",
    )
    out["physical"]["conditions"] = src["common"] | fixture.get("process", {})
    dt.physical(out)
    require(out["physical"]["status"] != "FAIL", "MINIMA", "contract")
    out["declared_process"] = "PASS"


def conditions(out, doc, t):
    report = out["conditions"]
    ceiling = out["physical"].get("conditions", {}).get("max_temperature_rise_c")
    report["basis"] = (
        "Numerical margins recomputed from declared model outputs only. No field re-solve."
    )
    report["thermal_limit_k"] = ceiling
    models = out["models"]
    models["reported_only"] = {
        k: t[k]
        for k in (
            "limits",
            "assumptions",
            "conversion",
            "error_status",
            "power_status",
            "guaranteed",
            "temperature_screen",
        )
        if k in t
    }
    failures = []
    margins = {}
    rises = {}
    for name, r in [
        ("coupled", t.get("coupled")),
        ("review", doc.get("review", {}).get("power")),
    ]:
        if isinstance(r, dict) and "max_rise_k" in r:
            require(
                r["converged"] and not r["measured"] and not r["qualified"],
                "THERMAL_SCOPE",
                name,
            )
            rises[name] = r["max_rise_k"]
            if ceiling is not None:
                require(
                    math.isclose(
                        ceiling - rises[name], r["thermal_margin_k"], abs_tol=1e-7
                    ),
                    "THERMAL_MARGIN",
                    name,
                )
    if "rise_c" in t:
        rises["design"] = t["rise_c"]
    if "physical" in t:
        metrics = t["physical"]
        for index, sample in enumerate(metrics["cases"]):
            result = sample["result"]
            require(
                result["converged"]
                and not result["qualified"]
                and not result["measured"],
                "THERMAL_SCOPE",
                index,
            )
            match(
                sample["max_rise_k"], result["max_rise_k"], "THERMAL_CROSSCHECK", index
            )
            rises[f"case_{index}"] = sample["max_rise_k"]
        dc = t["dc"]
        require(
            math.isclose(
                metrics["dc_with_pair_drop_v"],
                dc["conditional_v"] + metrics["worst_pair_mv"] / 1000,
                abs_tol=1e-9,
            ),
            "PAIR_DROP",
            "analog",
        )
        margins["input_v"] = dc["limit_v"] - metrics["dc_with_pair_drop_v"]
        margins["filter_db"] = t["filter"]["margin_db"]
        margins["declared_spi_min_ns"] = min(
            v for k, v in t["electrical"]["spi"].items() if k.endswith("_margin_ns")
        )
        models["unbounded"] = [dc["scope"], metrics["scope"]]
    if "budget" in t and "reference" in t:
        adc = t["budget"]
        ref = t["reference"]
        margins["adc_mv"] = adc["limit_mv"] - adc["conditional_mv"]
        require(
            math.isclose(margins["adc_mv"], adc["remaining_mv"], abs_tol=1e-9),
            "ERROR_MARGIN",
            "ADC",
        )
        margins["reference_mv_pp"] = (
            None
            if ref["board_ripple_mv_pp"] is None
            else ref["required_mv_pp"] - ref["board_ripple_mv_pp"]
        )
        if ref["ripple_verified"]:
            require(
                margins["reference_mv_pp"] is not None,
                "RIPPLE",
                "no reference evidence",
            )
        margins["host_sps"] = (
            t["electrical"]["schedule"]["max_channel_sps"] - t["rate_hz"]
        )
        models["unbounded"] = t["electrical"]["unbounded"] + [ref["scope"]]
    if rises and ceiling is not None:
        margins["temperature_k"] = ceiling - max(rises.values())
    if "conversion" in t:
        models["unbounded"] = [
            "Efficiency assumed, loaded regulation not proved.",
            "No energized check or dynamic sensor evidence.",
        ]
        require(
            t["conversion"]["evidence"] == "sensitivity_only"
            and 0 < t["conversion"]["efficiency_assumed"] < 1,
            "EFFICIENCY",
            "model",
        )
    for name, value in margins.items():
        require(value is None or math.isfinite(value), "NONFINITE", name)
        if value is not None and value < 0:
            failures.append(name)
    report.update(
        margins=margins,
        rise_k=rises,
        failed=failures,
        status="FAIL" if failures else "UNKNOWN",
    )
    if failures:
        out["status"] = "FAIL"
        out["issues"].append(
            dict(phase="conditions", code="LIMIT", where=",".join(failures))
        )


def readback(out, state, cam, lib):
    if cam is None:
        out["unknown"].append(
            "No manufacturing export supplied. No CAM inferred from PCB."
        )
        return
    from cam_022 import verify

    path = cam / "manifest.json"
    match(
        read(path),
        {
            f.name: digest(f)
            for f in cam.iterdir()
            if f != path and f.is_file() and not f.is_symlink()
        },
        "MANIFEST",
        "CAM",
    )
    require(
        all(f.is_file() and not f.is_symlink() for f in cam.iterdir()),
        "CAM_TREE",
        cam.name,
    )
    sale = dt.rows(cam / "BOM.csv", "ref,part")
    picks = dt.rows(cam / "placement.csv", "ref,x_um,y_um,face,ccw_after_mirror")
    match(
        sale,
        {ref: [item["mpn"]] for ref, item in out["parts"].items()},
        "CAM_SALES",
        "BOM.csv",
    )
    expected = {}
    for ref, item in out["parts"].items():
        place = item["placement"]
        expected[ref] = [*map(str, place["at_um"]), place["face"], str(place["angle"])]
    match(picks, expected, "CAM_PLACEMENT", "placement.csv")
    dt.process_table(cam, state["board"], state, out)
    result = verify(cam, state["board"], state["routes"], lib)
    match(result["nets"], out["counts"]["nets"], "CAM_NETS", "readback")
    out.update(cam="PASS", manifest_sha256=digest(path), readback=result)


def audit(path, engine, thermal=THERMAL, cam=None, project=None, contract=PUBLIC):
    out = dict(
        schema="solution-delivery/1",
        engine=engine,
        status="UNKNOWN",
        parts={},
        evidence={},
        issues=[],
        unknown=dt.UNKNOWN.copy(),
        physical=dict(status="UNKNOWN"),
        conditions=dict(status="UNKNOWN"),
        models=dict(status="UNKNOWN"),
        binding="UNKNOWN",
        geometry="UNKNOWN",
        identity="UNKNOWN",
        footprint="UNKNOWN",
        declared_process="UNKNOWN",
        cam="UNKNOWN",
        topology="UNKNOWN",
        hardware="UNKNOWN",
        production="UNKNOWN",
        certification="UNKNOWN",
    )
    stage = "binding"
    try:
        require(__debug__, "PYTHON_OPTIMIZED", "assertions", "UNSUPPORTED")
        require(engine in ADAPTERS, "ADAPTER", engine, "UNSUPPORTED")
        doc = read(path)
        t = doc.get("design", doc)
        require(
            not doc.get("qualified")
            and not doc.get("measured")
            and not doc.get("production")
            and not t["qualified"]
            and not t["measured"],
            "CLAIM",
            "summary",
        )
        out.update(
            source_sha256=digest(path),
            original={
                k: doc[k]
                for k in (
                    "status",
                    "ok",
                    "acceptance",
                    "holds",
                    "artifact",
                    "access",
                    "power",
                )
                if k in doc
            },
            design_status=t["status"],
        )
        if doc.get("engine"):
            match(
                doc["engine"],
                "analog_capture" if engine == "precision_adc" else engine,
                "ENGINE",
                "input",
            )
            match(dt.json_hash(doc["spec"]), doc["spec_sha256"], "SPEC", "review")
            if path.with_name("record.json").exists():
                dt.bind_input(out, path, doc, contract)
                if project is not None:
                    match(project, out["public"]["id"], "CONTRACT", "request")
                project = out["public"]["id"]
            if cam and doc["artifact"].get("manifest_sha256"):
                match(
                    digest(cam / "manifest.json"),
                    doc["artifact"]["manifest_sha256"],
                    "MANIFEST",
                    "artifact",
                )
        if engine == "analog_capture" and "budget" in t and "reference" in t:
            engine = "precision_adc"
        out["adapter"] = engine
        require("solution" in t, "SOLUTION", "placement or routes missing", "UNKNOWN")
        solution = t["solution"]
        state = doc.get("review", {}).get("candidate") or solution
        if state is not solution:
            diff = unique((k, v) for k, v in solution["board"].items() if k != "probes")
            match(
                {k: v for k, v in state["board"].items() if k != "probes"},
                diff,
                "REVISION",
                "candidate",
            )
            require(
                set(solution["board"]["probes"]) <= set(state["board"]["probes"]),
                "PROBE_SET",
                "candidate",
            )
        state = dict(state, key=state.get("key") or t["key"])
        out["key"] = state["key"]
        lib = bind(t, state, out, thermal, engine)
        stage = "declared_process"
        process(state, out, project, contract)
        stage = "geometry"
        out["copper"] = copper_graph(state["board"], state["routes"], out["parts"])
        out["geometry"] = "PASS"
        stage = "cam"
        readback(out, state, cam, lib)
        stage = "conditions"
        conditions(out, doc, t)
        if doc.get("holds") or doc.get("artifact", {}).get("status") == "blocked":
            out["status"] = "FAIL"
            out["issues"].append(
                dict(phase="original", code="BLOCKED", where=doc.get("holds", []))
            )
        if t.get("open") or solution.get("open") or state.get("open"):
            raise AuditError("ORIGINAL_OPEN", "upstream")
    except Exception as exc:
        if isinstance(exc, AuditError):
            code, where, status = exc.code, exc.location, exc.status
        else:
            code, where = "INPUT", f"{type(exc).__name__} {str(exc)[:180]}"
            status = "UNSUPPORTED" if isinstance(exc, ImportError) else "FAIL"
        out["issues"].append(dict(phase=stage, code=code, where=where))
        out["status"] = status
        if stage == "conditions":
            out["conditions"]["status"] = status
        elif stage == "binding" and out["binding"] == "PASS":
            out["topology"] = status
        else:
            out[stage] = status
    return out


def summary(out):
    result = {
        k: out[k]
        for k in (
            "engine",
            "binding",
            "identity",
            "topology",
            "footprint",
            "geometry",
            "declared_process",
            "cam",
            "status",
            "issues",
        )
    }
    result.update(
        conditions=out["conditions"]["status"], models=out["models"]["status"]
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", required=True, choices=ADAPTERS)
    parser.add_argument("--design", type=Path, required=True)
    parser.add_argument("--thermal", type=Path, default=THERMAL)
    parser.add_argument("--cam", type=Path)
    parser.add_argument(
        "--project",
        type=int,
        help="Public contract ID for checking process and conditional margins only.",
    )
    parser.add_argument("--public", type=Path, default=PUBLIC)
    parser.add_argument("--out", type=Path, required=True)
    opt = parser.parse_args()
    result = audit(
        opt.design, opt.engine, opt.thermal, opt.cam, opt.project, opt.public
    )
    opt.out.mkdir(parents=True, exist_ok=False)
    dt.save(opt.out / "ledger.json", result)
    dt.save(opt.out / "audit.json", summary(result))
    print(json.dumps(summary(result), ensure_ascii=False))
    return (
        1
        if result["status"] == "FAIL"
        else 2
        if result["status"] == "UNSUPPORTED"
        or any(
            result[k] != "PASS"
            for k in ("binding", "geometry", "cam", "declared_process", "topology")
        )
        else 0
    )


if __name__ == "__main__":
    sys.exit(main())
