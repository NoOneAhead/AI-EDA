"""Bind a detailed dual-SAR search to the local catalog. Winner ERC is separate."""

import math
import re
from pathlib import Path

from delivery_042 import AuditError, digest, match, require, verified


def _version(value):
    require(type(value) is int and 0 < value < 2**64, "ADC_VERSION", value)
    return value


def _numbers(obj, keys, *, positive=False):
    for key in keys.split():
        v = obj.get(key)
        require(
            type(v) in (float, int)
            and math.isfinite(v)
            and (v > 0 if positive else v >= 0),
            "ADC_MODEL",
            key,
        )


def _model(card, adc, parts, base):
    name = adc["mpn"]
    require(
        name.strip()
        and card["package"].strip()
        and card["source"].strip()
        and card["locator"].strip()
        and re.fullmatch("[0-9a-fA-F]{64}", card["source_sha256"]),
        "ADC_REFERENCE",
        name,
    )
    p, lim, pins = card["parameters"], card["limits"], adc["pin_map"]
    functions = {
        "vdd": (("VDD", "REF/VDD"), "power_in"),
        "gnd": (("GND",), "ground_in"),
        "cs_n": (("CS_N",), "input"),
        "vin": (("VIN",), "input"),
        "sdata": (("SDATA", "SDO"), "io"),
        "sclk": (("SCLK",), "input"),
    }
    match(set(pins), set(functions) | {"mandatory_nc"}, "ADC_PIN", name)
    sites = [(pins[k], *v) for k, v in functions.items()]
    sites.extend((n, ("NC",), "nc") for n in pins["mandatory_nc"])
    count = len(sites)
    require(
        all(type(i) is int for i, *_ in sites)
        and all(
            len(card[k]) == count for k in ("roles", "functions", "pads_um", "pins")
        ),
        "ADC_PIN",
        name,
    )
    for i, (pin, names, role) in enumerate(sorted(sites, key=lambda x: x[0])):
        require(
            pin == i + 1
            and card["pins"][i] == str(pin)
            and card["functions"][i] in names
            and card["roles"][i] == role,
            "ADC_PIN",
            f"{name}.{pin}",
        )
        x, y, w, h = card["pads_um"][i]
        require(
            all(type(v) is int for v in [x, y, w, h]) and w > 0 and h > 0,
            "ADC_LAND",
            f"{name}.{pin}",
        )
    _numbers(
        adc,
        "min_sclk_hz max_sclk_hz max_sps frame_clocks iq_test_ma "
        "release_max_ns quiet_min_ns setup_min_ns enable_max_ns access_max_ns hold_min_ns",
        positive=True,
    )
    _numbers(lim, "input_leak_ua sdata_off_leak_ua")
    _numbers(lim, "tue_lsb" if "tue_lsb" in lim else "adc_b_grade_tue_lsb")
    for k in ("ambient_c", "voltage_v", "duty_pct", "model_voltage_v"):
        if k == "model_voltage_v" and k not in lim:
            continue
        lo, hi = lim[k]
        require(
            all(type(v) in (int, float) and math.isfinite(v) for v in [lo, hi])
            and lo < hi,
            "ADC_MODEL",
            k,
        )
    require(
        p["serial"] == "tristate_output"
        and p["reference"] == "VDD"
        and adc["bits"] == p["bits"] == 12
        and adc["frame_clocks"] == 16
        and adc["min_sclk_hz"] <= adc["max_sclk_hz"],
        "ADC_MODEL",
        name,
    )
    bypass = parts[adc["bypass_mpn"]]["parameters"]["c_f"] * 1e9
    if not base or "bypass_nf" in p:
        require(bypass > 0 and abs(p["bypass_nf"] - bypass) < 1e-8, "ADC_BYPASS", name)
    if not base:
        _numbers(
            adc,
            "iq_test_sps iq_test_sclk_hz sdata_load_pf_test edge_ns_test",
            positive=True,
        )
        if adc.get("iq_test_v") is not None:
            _numbers(adc, "iq_test_v", positive=True)
        else:
            lo, hi = adc["iq_test_v_range"]
            _numbers(dict(lo=lo, hi=hi), "lo hi", positive=True)
            require(lo <= hi, "ADC_MODEL", "iq_test_v_range")
        match(p["leading_zeros"], 4, "ADC_MODEL", "leading_zeros")
    if "conversion_min_ns" in adc:
        require("acquisition_max_ns" not in lim, "ADC_MODEL", "ambiguous protocol")
        _numbers(
            adc,
            "t_cycle_max_ns acquisition_min_ns conversion_min_ns hold_eoc_min_ns "
            "cs_high_min_ns sdata_load_pf_test edge_ns_test",
            positive=True,
        )
        _numbers(lim, "sdata_off_cap_pf tue_lsb")
        require(
            p["leading_zeros"] == 4
            and adc["sdata_load_pf_test"] > lim["sdata_off_cap_pf"],
            "ADC_MODEL",
            name,
        )
    else:
        _numbers(lim, "acquisition_max_ns", positive=True)


def _catalog(root):
    path = root / "analog" / "parts.json"
    index = path.with_name("converters.json")
    book, reg = verified(path), verified(index)
    match((book["schema"], book["units"]), ("AnalogParts/1", "um"), "ADC_BOOK", path)
    match(set(reg), {"schema", "version", "alternatives"}, "ADC_REGISTRY", index)
    match(reg["schema"], "ConverterSources/1", "ADC_REGISTRY", index)
    refs = reg["alternatives"]
    require(isinstance(refs, list) and len(refs) <= 16, "ADC_REGISTRY", index)
    proof = dict(
        base_sha256=digest(path),
        index_sha256=digest(index),
        version=_version(reg["version"]),
        sources={},
    )
    first = book["interfaces"]["adc"]
    _model(book["parts"][first["mpn"]], first, book["parts"], True)
    models = {first["mpn"]: first}
    for ref in refs:
        match(
            set(ref),
            {"book", "schema", "version", "package", "mpn"},
            "ADC_REGISTRY",
            index,
        )
        sub, name = ref["book"], ref["mpn"]
        _version(ref["version"])
        require(
            re.fullmatch("[A-Za-z0-9_]{1,64}", sub)
            and name.strip()
            and ref["schema"].strip()
            and name not in book["parts"]
            and name not in models,
            "ADC_ID",
            name,
        )
        file = root / sub / "parts.json"
        require(file.resolve().is_relative_to(root.resolve()), "ADC_PATH", sub)
        ext = verified(file)
        match((ext["schema"], ext["units"]), (ref["schema"], "um"), "ADC_BOOK", sub)
        adc, card = ext["interfaces"]["adc"], ext["parts"][name]
        match(adc["mpn"], name, "ADC_ID", sub)
        require(
            ref["package"].strip() and card["package"] == ref["package"],
            "ADC_PACKAGE",
            name,
        )
        _model(card, adc, book["parts"], False)
        models[name] = adc
        proof["sources"][name] = {
            k: ref[k] for k in ("book", "version", "package", "schema")
        }
        proof["sources"][name].update(
            parts_sha256=digest(file),
            **{k: card[k] for k in ("source", "source_sha256", "locator")},
        )
    return models, proof, book


def audit_registry(source, spec, library=Path("library"), *, bom=None):
    """Check all configured candidates, even non-winning ones. No implicit legacy fallback."""
    try:
        match(spec["adc_choice"], "auto", "ADC_MODE", "automatic selection")
        models, proof, book = _catalog(Path(library))
        actual = source["schematic"]["bom"]
        if bom is not None:
            match(actual, bom, "ADC_BOM", "design/source")
        used = set(actual.values())
        require(
            used <= set(book["parts"]) | set(models), "ADC_BOM", "unresolved material"
        )
        match(used & set(models), {source["adc_mpn"]}, "ADC_BOM", "converter")
        proof["base_schema"] = book["schema"]
        proof["materials"] = {
            mpn: {
                k: part.get(k)
                for k in ("package", "source", "locator", "source_sha256")
            }
            for mpn, part in book["parts"].items()
            if mpn in used or mpn == next(iter(models))
        }
        selection = source["selection"]
        docs, rows = selection["knowledge"], selection["candidates"]
        _version(docs["version"])
        for src in docs["sources"].values():
            _version(src["version"])
        match(docs, proof, "ADC_EVIDENCE", "registry binding")
        match(
            [r["mpn"] for r in rows], list(models), "PORTFOLIO", "ordered rank domain"
        )
        available = {}
        for row in rows:
            name = row["mpn"]
            adc = models[name]
            if row["status"] == "rejected":
                require(
                    row["ok"] is False
                    and row["error"].strip()
                    and set(row) == {"mpn", "ok", "status", "error"},
                    "ADC_REJECT",
                    name,
                )
                continue
            match(row["stress_ma_per_adc"], adc["iq_test_ma"], "ADC_CURRENT", name)
            currents = dict(
                v=adc.get("iq_test_v"),
                sps=adc.get("iq_test_sps"),
                hz=adc.get("iq_test_sclk_hz"),
            )
            currents["v_range"] = adc.get("iq_test_v_range")
            match(row["iq_test"], currents, "ADC_TEST", name)
            match(row.get("scope"), adc.get("scope"), "ADC_SCOPE", name)
            status = row["status"]
            complete = status in ("review_required", "geometry_only_screen_failed")
            require(
                row["ok"] is (status in ("review_required", "netlist")),
                "ADC_STATUS",
                name,
            )
            worst = math.inf
            if source["stage"] == "route":
                require(
                    complete or status in ("partial", "no_candidate"),
                    "ADC_STATUS",
                    name,
                )
                trials = row["trials"]
                require(
                    row["attempts"] == len(trials) > 0
                    and [i for i, t in enumerate(trials) if t.get("ok") is True]
                    == ([len(trials) - 1] if complete else []),
                    "ADC_HISTORY",
                    name,
                )
                if complete:
                    _numbers(row, "spread_rise_k single_pin_rise_k dc_v board_dc_v")
                    worst = max(row["spread_rise_k"], row["single_pin_rise_k"])
            else:
                match(
                    (source["stage"], status),
                    ("netlist", "netlist"),
                    "ADC_STATUS",
                    name,
                )
            available[name] = (row["ok"], complete, -worst, -adc["iq_test_ma"])
        require(available, "ADC_EMPTY", "winner expected")
        selected = max(available, key=available.get)
        match(source["adc_mpn"], selected, "PORTFOLIO", "ranking")
        materials = proof.pop("materials", {})
        for name, ref in proof["sources"].items():
            proof["sources"][name] = {
                k: ref[k] for k in ("book", "version", "parts_sha256")
            }
        return dict(
            **proof,
            mpns=list(models),
            selected=selected,
            materials=len(materials),
            missing_source_sha256=sorted(
                k for k, m in materials.items() if m["source_sha256"] is None
            ),
        )
    except (
        OSError,
        AttributeError,
        IndexError,
        KeyError,
        ValueError,
        TypeError,
        OverflowError,
    ) as e:
        raise AuditError("ADC_INVALID", str(e)) from e
