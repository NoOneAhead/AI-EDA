"""Offline checks for the four-input, external reference, multiplexed precision profile."""

from collections import Counter
from copy import deepcopy
from math import dist
from pathlib import Path

import carrier_physical_061 as carrier
import precision_parts_037 as adc
from capture_erc_061 import stamp, verified, read, digest
from peer_061 import ratings, operating_row
from precision_evidence_047 import BASE, rail_loads
from usb_review_046 import check, Paths, pin_xy


def cards(root):
    paths = {
        k: root / "library" / k / "parts.json" for k in ("precision", *adc.IMPORTS)
    }
    book = adc.merge(
        verified(paths["precision"]), {k: verified(paths[k]) for k in adc.IMPORTS}
    )
    adc.verify(book)
    return book, {k: digest(p) for k, p in paths.items()}


def install(q, src, book, hashes, root):
    """Match the registered artwork, preserving the original ADC pin and rating evidence."""
    lp = root / adc.BOOK.with_name("lands.json")
    lands = verified(lp)
    adc.fields(lands, schema="BookLands/1", units="um", base_sha256=hashes["precision"])
    row = lands["parts"][adc.ADC]
    revision = {"sha256": digest(lp), "versions": {adc.ADC: row["version"]}}
    check(
        row["version"] == "PBS32-01"
        and row["source"] == "https://www.ti.com/lit/ds/symlink/tvp5150am1-ep.pdf"
        and row["source_sha256"]
        == "050f6da931318e646024d9b1937bdafcb7b6b5c7bed835013b456be744393a20"
        and src["book_lands"] == revision,
        "PBS drawing",
    )
    # Pin 1 starts in the upper-left. Rotate the eight lands on each side.
    side = [[-3100, y, 1600, 300] for y in range(1750, -1751, -500)]
    pads = []
    for _ in range(4):
        pads.extend(side)
        side = [[-y, x, h, w] for x, y, w, h in side]
    adc.fields(
        row,
        pads_um=pads,
        mask_clearance_um=50,
        paste_um=[[w - 50, h - 50] for _, _, w, h in pads],
    )
    book = deepcopy(book)
    book["parts"][adc.ADC].update(pads_um=pads, mask_clearance_um=50)
    # assembly::stock::apply raises the opening on each side to 50 um.
    # Apply only the sourced profile, and still compare every pad exactly.
    stock = root / "library/laminate/choices.json"
    choices = read(stock)
    lam = src["laminate"]
    check(
        lam in choices["choices"]
        and src["stock_provenance"]
        == dict(source=choices["source"], scope=choices["scope"], sha256=digest(stock))
        and lam["copper_um"] == q["board"]["copper"]
        and lam["dielectric_um"] == q["board"]["dielectric"],
        "precision laminate",
    )
    for mpn in set(q["bom"].values()):
        card = book["parts"][mpn]
        m = max(50, card.get("mask_clearance_um", 30))
        check(m <= card.get("mask_clearance_max_um", m), "excessive opening " + mpn)
        card["mask_clearance_um"] = m
    legacy = verified(root / adc.HDI)
    version = "DBV0005A-01"
    reg = verified(root / "library/hdi/revisions.json")["entries"][adc.LDO][version]
    check(src["package_revisions"] == {adc.LDO: version}, "regulator revision")
    for p in q["board"]["parts"]:
        mpn, x = p["mpn"], p["package"]
        card = book["parts"][mpn]
        check(
            not p["bottom"]
            and p["rot"] in (0, 90, 180, 270)
            and x["kind"] == card["package"]
            and x["body"] == card["body_um"]
            and x["height"] == card["height_um"]
            and {t[4] for t in x["sites"]} == set(x["lands"]) == set(card["pins"])
            and all(t[0] == t[4] for t in x["sites"])
            and x["source"]["ref"] == card["source"]
            and x["source"].get("land_revision") == revision["versions"].get(mpn)
            and x["source"].get("footprint_revision")
            == src["package_revisions"].get(mpn),
            "part source or placement " + p["id"],
        )
        if mpn == adc.LDO:
            adc.fields(
                reg,
                base_sha256=stamp(legacy[mpn]),
                package_sha256=stamp(x),
                source_sha256=card["source_sha256"],
            )
    # board_check derives VIN/VIO/GND from physical header and regulator pins.
    b = q["board"]
    check(
        set(b["planes"]) == {"2", "3"}
        and b["planes"] == src["request"]["board"]["planes"],
        "missing or changed interior plane",
    )
    return (
        book,
        legacy,
        dict(
            dual_ground=b["planes"]["3"] == b["ground"],
            paste_um={adc.ADC: row["paste_um"]},
        ),
    )


def bypass(q, src, n):
    """Bind declared pad distances and traverse actual traces to each rail or its first plane."""
    b = q["board"]
    nets = q["nets"]
    pos = pin_xy(b)
    pin = {p: net for net, terms in nets.items() for p in terms}
    graph = {
        r["net"]: Paths(b, r, {p: pos[p] for p in nets[r["net"]]}) for r in q["routes"]
    }
    top = {
        r["net"]: Paths(b, dict(r, vias=[]), graph[r["net"]].terminals)
        for r in q["routes"]
        if r["net"] in (n["vin"], n["vio"], n["vref"])
    }
    g = n["ground"]
    check(
        len(graph) == len(q["routes"]) == len(nets)
        and not any(v.get("nfp") for r in q["routes"] for v in r["vias"]),
        "missing net or unsupported NFP",
    )
    exits = {
        name: {p: graph[name].exit(p) for p in nets[name]}
        for name in sorted(set(b["planes"].values()))
    }
    returns = exits[g]
    for net, terms in nets.items():
        if net in exits:
            check(None not in exits[net].values(), "no connection to plane " + net)
        else:
            connected = graph[net].shortest(terms[0])
            check(all(pos[t] in connected for t in terms), "open copper " + net)
    u, r, reg = n["adc"] + ".", n["reference"] + ".", n["ldo"] + "."
    # (target terminal, capacitor material, capacitor pin, pad distance)
    required = Counter(
        [
            (u + "26", adc.COUT, "1", 5000),
            (u + "16", adc.COUT, "1", 5000),
            (u + "15", adc.COUT, "1", 5500),
            (u + "30", adc.CIN, "1", 4500),
            (u + "29", adc.CIN, "2", 5000),
            (reg + "1", adc.BULK, "1", 5000),
            (reg + "5", adc.BULK, "1", 5000),
            (r + "2", adc.COUT, "1", 6200),
            (r + "2", adc.CIN, "1", 4800),
            (r + "7", adc.BULK, "1", 5000),
            *((u + str(z["positive_pin"]), adc.C0G, "1", 8900) for z in n["branches"]),
        ]
    )
    near = b["rules"]["near"]
    check(
        sorted(src["request"]["placement"]["near"]) == sorted(near), "moved bypass rule"
    )
    rows = []
    used = set()
    attached = {}
    via_feeds = []
    for a, t, limit in near:
        ref, num = a.split(".")
        mpn = q["bom"][ref]
        required[t, mpn, num, limit] -= 1
        used.add(ref)
        attached[t, mpn] = ref
        d = dist(pos[a][:2], pos[t][:2])
        back = ref + ".2"
        check(
            pin[a] == pin[t] and pin[back] == g and d <= limit, "bypass or filter " + a
        )
        length = graph[pin[t]].shortest(a).get(pos[t])
        direct = top[pin[t]].shortest(a).get(pos[t]) if pin[t] in top else None
        if t in (u + "15", u + "16", u + "26", u + "30") and direct is None:
            via_feeds.append([a, t])
        rows.append(
            dict(
                target=t,
                pad=a,
                mpn=mpn,
                center_um=d,
                limit_um=limit,
                trace_um=None if length is None else length[0],
                top_feed_um=None if direct is None else direct[0],
                first_ground_plane_um=returns[back],
                target_plane_um=exits.get(pin[t], {}).get(t),
                pad_plane_um=exits.get(pin[a], {}).get(a),
            )
        )
    caps = {
        k for k, m in q["bom"].items() if m in (adc.C0G, adc.CIN, adc.COUT, adc.BULK)
    }
    check(
        not any(required.values())
        and used == caps
        and attached[u + "30", adc.CIN] == attached[u + "29", adc.CIN]
        and attached[u + "15", adc.COUT] == attached[u + "16", adc.COUT],
        "missing or reused capacitor",
    )
    sense = graph[n["vref"]].shortest(r + "7")[pos[r + "6"]]
    return dict(
        status="PASS",
        rows=rows,
        capacitors=len(caps),
        missing=[],
        planes=b["planes"],
        first_plane_um=exits,
        via_only_adc_feeds=via_feeds,
        force_to_sense=dict(
            path_um=sense[0], layer_steps=sense[1], kelvin_verified=False
        ),
        basis="SBAS660C pp.36,98-99. Avoid vias in supply feeds. REF70 SNAS781G p.29. Force and sense drop not validated.",
        scope=(
            "Nominal capacitors. IOVDD/DVDD share one bypass. "
            "Distances follow final trace centrelines to the first same-net plane. "
            "Variable widths do not shorten paths or introduce overlap shortcuts. "
            "Bridge edits, actual widths and copper continuity require separate origin and CAM checks. "
            "No effective capacitance, ESR or return impedance claim."
        ),
    )


def application(q, book, n, spec, budget):
    parts = book["parts"]
    vin = spec["supply_v"]
    lo, hi = [vin * (1 + i * spec["input_tolerance"]) for i in (-1, 1)]
    rails = {
        n["vin"]: hi,
        n["vio"]: spec["logic_v"] * (1 + parts[adc.LDO]["limits"]["output_tolerance"]),
        n["vref"]: budget["reference_dc_v"][1] + spec["max_reference_pp_mv"] / 1000,
        **{a["filter_net"]: spec["input_v"][1] for a in n["branches"]},
    }
    analog = {a["series"] for a in n["branches"]}
    records = {}
    for p in q["board"]["parts"]:
        ref, m = p["id"], p["mpn"]
        c = parts[m]
        lim = c["limits"]
        known, pressure = {}, {}
        if m in (adc.ADC, adc.REF, adc.LDO):
            low, high = (
                lim["avdd_v"]
                if m == adc.ADC
                else lim["input_v"]
                if m == adc.LDO
                else [lim["enable_min_v"], lim["input_max_v"]]
            )
            known.update(input_low_v=lo - low, input_high_v=high - hi)
            if "ta_c" in lim:
                known.update(
                    ambient_low_c=spec["ambient_c"][0] - lim["ta_c"][0],
                    ambient_high_c=lim["ta_c"][1] - spec["ambient_c"][1],
                )
            if m == adc.ADC:
                known.update(
                    bits=c["parameters"]["bits"] - spec["min_bits"],
                    spi_hz=lim["spi_max_hz"] - book["interfaces"]["adc"]["spi_hz"],
                )
                pressure["digital_high_v"] = lim["dvdd_v"][1] - rails[n["vio"]]
                missing = [
                    "AVDD and active SPI currents, zero-input leakage, common-mode INL, noise, digital load"
                ]
            elif m == adc.REF:
                pressure["headroom_mv"] = budget["loaded_ref_headroom_mv"]
                missing = [
                    "REFP0 and OUTS load, effective C and ESR, ripple, aging, hysteresis"
                ]
            else:
                pressure["headroom_v"] = lo - rails[n["vio"]] - lim["dropout_max_v"]
                missing = [
                    "Junction temperature, loaded regulation, inrush and effective C"
                ]
        elif "c_f" in c["parameters"]:
            known["rated_v"] = lim["rated_v"] - rails[p["bind"]["1"]]
            missing = [
                "Leakage and effective capacitance at bias and temperature, surge"
            ]
        elif "r_ohm" in c["parameters"]:
            peak = spec["input_v"][1] if ref in analog else rails[n["vio"]]
            known["rated_v"] = lim["rated_v"] - peak
            if m == adc.PULL:
                rmin = min(
                    x for t in adc.RC_CORNERS[0] for x in adc.values(c, "r_ohm", t)
                )
                pressure["static_70c_w"] = lim["rated_w_70c"] - peak**2 / rmin
            missing = ["Transient current, film temperature and derating above 70 C"]
        else:
            known["pitch_um"] = -abs(c["parameters"]["pitch_um"] - 2540)
            missing = ["Mating connector and simultaneous contact load"]
        bad = [k for k, v in known.items() if v < 0]
        records[ref] = dict(
            mpn=m,
            status="FAIL" if bad else "UNKNOWN",
            violations=bad,
            requires=missing,
            margins=known,
            pressure=pressure,
            limits=lim,
            source=c["source"],
            locator=c["locator"],
            source_sha256=c.get("source_sha256"),
        )
    failed = sorted(k for k, v in records.items() if v["violations"])
    app = dict(
        status="FAIL" if failed else "UNKNOWN",
        components=records,
        failed=failed,
        missing=sorted(records.keys() - set(failed)),
    )
    ratings(app, q["bom"])
    return app


def evidence(q, src, book, spec):
    io = book["interfaces"]
    check(
        src["mode"] == io["mode"]
        and src["conditions"] == io["conditions"]
        and src["reference"] == src["electrical"]["reference"]
        and src["budget"] == src["electrical"]["budget"],
        "mode or claim drift",
    )
    report = dict(rc=adc.filters(book), timing=adc.scheduling(io["adc"]))
    report["budget"] = adc.error_budget(book, report["rc"][-1])
    report["comparison"] = adc.cross_check(src, report)
    e = src["electrical"]
    check(
        e["supply_v"]
        == [spec["supply_v"] * (1 + t * spec["input_tolerance"]) for t in (-1, 1)]
        and e["input_v"] == spec["input_v"]
        and e["reference"]["load_ma_assumed"]
        == report["budget"]["assumed_ref_load_abs_ma"]
        and e["reference"]["required_mv_pp"] == spec["max_reference_pp_mv"]
        and e["budget"]["limit_mv"] == spec["max_input_error_mv"]
        and e["schedule"]["sclk_hz"] == io["adc"]["spi_hz"]
        and e["schedule"]["serial_clocks"] == io["mode"]["spi_clocks_per_channel"],
        "electrical assumptions",
    )
    # SBAS660C pp.8 and 12. 3.3 V logic does not fix the host's actual VOH.
    # The host must also remain within the *local* IOVDD during sequencing.
    t = book["parts"][adc.LDO]["limits"]["output_tolerance"]
    v = spec["logic_v"]
    vlo, vhi = v * (1 - t - 0.03), v * (1 + t)
    for x, y in zip(e["dvdd_if_budget_met_v"], [vlo, vhi], strict=True):
        adc.same(x, y, "IOVDD")
    lim = book["parts"][adc.ADC]["limits"]
    report["logic"] = dict(
        iovdd_v=[vlo, vhi],
        vih_required_v=vhi * lim["vih_min_frac"],
        vil_allowed_v=vlo * lim["vil_max_frac"],
        high_ceiling_margin_if_nominal_v=vlo - v,
        host_verified=False,
        scope="SBAS660C pp.8,12. Independent nominal host voltage at the ADC pin is a stress case. Host VOH and sequencing unknown.",
    )
    loads = src["recommended_conditions"]
    rail_loads(loads)
    pin = adc.connected(q, book)
    for a in loads["loads"]:
        p, g = a["source"]
        s, t = a["sink"]
        check(
            pin[p] == pin[s]
            and pin[g] == pin[t] == q["board"]["ground"]
            and a["voltage_v"]
            == {
                adc.TWO: spec["supply_v"],
                adc.REF: io["reference"]["output_v"],
                adc.LDO: spec["logic_v"],
            }[q["bom"][p.split(".")[0]]],
            "condition port",
        )
    report["rated_load_sensitivity"] = adc.error_budget(
        book, report["rc"][-1], max_load_ma=10
    )
    report["qualified"] = False
    return report


def audit(pkg, mutate=True, root=Path("."), *, parent=None):
    root = Path(root)
    d, src, idx, proof = carrier.package(Path(pkg), parent=parent)
    spec = idx["design_spec"]
    check(
        idx["engine"] == "analog_capture"
        and spec == idx["base_spec"] == read(root / BASE)
        and idx["books"] == ["precision", "analog", "can485"]
        and not d["open"]
        and d["board"]["parts"] == src["solution"]["board"]["parts"]
        and src["recommended_conditions"] == d["recommended_conditions"],
        "precision input, solution or loads",
    )
    q = dict(d["schematic"], board=d["board"], routes=d["routes"])
    raw, hashes = cards(root)
    book, legacy, options = install(q, src, raw, hashes, root)
    n = adc.board_check(q, book, legacy, **options)
    m14 = bypass(q, src, n)
    e = evidence(q, src, book, spec)
    app = application(q, book, n, spec, e["budget"])
    binding = dict(
        board=proof["board"],
        revision=proof["revision"],
        receipt=proof["receipt_sha256"],
        routes_sha256=proof["routes_sha256"],
    )
    app["binding"] = binding
    limit = spec["max_input_error_mv"]
    operating = {
        "M06": operating_row(
            [
                "Input bias near ground, switched charge, return offsets, hysteresis, actual reference ripple and noise"
            ],
            dict(
                conditional_mv=limit - e["comparison"]["engine_conditional_mv"],
                rated_load_mv=limit
                - e["rated_load_sensitivity"]["with_asymmetric_ripple_uv"] / 1000,
            ),
        ),
        "M07": operating_row(
            ["Host setup/hold, service latency, loading and interconnect"],
            dict(
                slot_us=e["timing"]["host_slack_us"],
                channel_sps=e["timing"]["sps_per_channel"] - spec["rate_hz"],
                nominal_host_ceiling_v=e["logic"]["high_ceiling_margin_if_nominal_v"],
            ),
        ),
    }
    result = dict(
        **binding,
        erc=True,
        status="FAIL" if app["failed"] else "PASS",
        m14=m14,
        application=app,
        operating=operating,
        electrical=e,
        assembly=n,
        books=hashes,
        book_lands=src["book_lands"],
        authority="Offline structural and conditional bounds only. No guaranteed accuracy or measured ripple.",
    )
    if mutate:
        bad = adc.deck_faults(q, book, legacy, n, **options)
        altered = deepcopy(q)
        header = next(p for p in altered["board"]["parts"] if p["id"] == n["power"])
        land = header["package"]["lands"]["1"]
        land["mask"] = [s + 60 for s in land["size"]]
        bad["old_mask"] = adc.rejects(
            lambda: adc.board_check(altered, book, legacy, **options)
        )
        altered = deepcopy(src)
        altered["stock_provenance"]["sha256"] = "0" * 64
        bad["stock_digest"] = adc.rejects(
            lambda: install(q, altered, raw, hashes, root)
        )
        altered = deepcopy(q)
        next(p for p in altered["board"]["parts"] if p["id"] == n["adc"])["package"][
            "source"
        ].pop("land_revision")
        bad["lost_drawing"] = adc.rejects(
            lambda: install(altered, src, raw, hashes, root)
        )
        altered = deepcopy(q)
        del altered["board"]["planes"]["3"]
        bad["missing_inner"] = adc.rejects(
            lambda: install(altered, src, raw, hashes, root)
        )
        altered = deepcopy(src)
        altered["electrical"]["reference"]["ripple_verified"] = True
        bad["guaranteed_ripple"] = adc.rejects(lambda: evidence(q, altered, book, spec))
        altered = deepcopy(src)
        altered["electrical"]["schedule"]["max_channel_sps"] += 1
        bad["optimistic_rate"] = adc.rejects(lambda: evidence(q, altered, book, spec))
        for net in sorted(set(q["board"]["planes"].values())):
            altered = deepcopy(q)
            next(r for r in altered["routes"] if r["net"] == net)["vias"].clear()
            bad["plane_open_" + net] = adc.rejects(lambda: bypass(altered, src, n))
        altered = deepcopy(q)
        altered["board"]["rules"]["near"].pop()
        bad["missing_bypass"] = adc.rejects(lambda: bypass(altered, src, n))
        altered = deepcopy(book)
        altered["parts"][adc.ADC]["limits"]["avdd_v"][1] = spec["supply_v"]
        check(
            application(q, altered, n, spec, e["budget"])["failed"] == [n["adc"]],
            "ignored overvoltage",
        )
        bad["avdd"] = "FAIL"
        result["rejected"] = bad
    return result
