"""Recover a signed stack choice and compare fabricated art with one supplier at a time."""

from math import hypot, isfinite
from pathlib import Path

import readback_034 as rb
from carrier_physical_061 import check, canonical


FINE_SHA256 = "cfcd07e1f783af6ecd73d8b3de4873a3604c75bad1f5772a4b7f8a382020b842"


CLASS3_SERVICE = {
    "process": "Advanced PCB",
    "board_spec": "IPC 6012 Class 3",
    "mask_class": "IPC-SM-840 H",
    "inspection": ["Microsection Inspection Report", "Default Inspection Report"],
    "source": "qorder",
    "mask_reference": "qmask",
    "quality_reference": "wayqc",
}


def periphery(cards, root, source):
    """Rebuild rectangular lead art from the signed drawing. Never move a pin or centre pad."""
    if "fine_stock" not in source:
        return cards
    path = Path(root) / "library/laminate/fine.json"
    check(
        rb.sha(path.read_bytes()) == FINE_SHA256 == source["fine_stock"]["stock_provenance"]["sha256"],
        "E_FINE_DRAWING",
    )
    screen = rb.reference(path)["screen"]
    table = screen["periphery"]
    result = cards.copy()
    for name in cards.keys() & table.keys():
        r, base = table[name], cards[name]
        count = r["count"]
        mask = r["mask_um"]
        check(
            base["source"] == r["source"]
            and base["source_sha256"] == r["source_sha256"]
            and not r["qualified"]
            and base["ep"]["pin"] == count + 1 == len(base["pads_um"])
            and base.get("mask_clearance_um", base["ep"]["mask_clearance_min_um"]) <= mask <= 76,
            "E_FINE_ORIGIN",
            name,
        )
        dims = r["art_um"]
        pads = []
        for x, y, w, h in base["pads_um"][:-1]:
            check(
                sorted((w, h)) == r["nominal_um"]
                and 0 < dims[0] < dims[1]
                and all(9 * b <= 10 * a <= 10 * b for a, b in zip(dims, sorted((w, h)), strict=True)),
                "E_FINE_GEOMETRY",
                name,
            )
            pads.append([x, y, *(dims if w < h else dims[::-1])])
        pads.append(base["pads_um"][-1])
        result[name] = dict(base, pads_um=pads, peripheral_opening_um=mask)
        if "capped_barrel" in r:
            cap = r["capped_barrel"]
            tool, bore, land = cap["to_um"]
            check(
                bore == cap["from_um"][1]
                and tool - bore == 2 * screen["artwork_inspection"]["wall_min_um"]
                and land - tool >= cap["from_um"][2] - cap["from_um"][0],
                "E_FINE_EP",
            )
            vias = base["ep"]["vip_um"]
            check(
                len(vias) == cap["count"]
                and all(
                    before == cap["from_um"]
                    and 2 * abs(x) + land <= pads[-1][2]
                    and 2 * abs(y) + land <= pads[-1][3]
                    for x, y, *before in vias
                ),
                "E_FINE_EP",
            )
            result[name]["ep"] = dict(base["ep"], vip_um=[[x, y, tool, bore, land] for x, y, *_ in vias])
    if "fanout" in source["fine_stock"]:
        for name, delta in source["fine_stock"]["fanout"]["shrink_um"].items():
            r, base = screen["passive_art"][name], cards[name]
            w, h = r["from_um"]
            pitch = r["pitch_um"]
            check(
                base["source"] == r["source"]
                and r["qualified"] is False
                and base["roles"] == ["passive"] * 2
                and base["pads_um"] == [[-pitch // 2, 0, w, h], [pitch // 2, 0, w, h]]
                and type(delta) is int
                and 0 < delta == r["shrink_um"] <= min(w // 10, 40),
                "E_FINE_PASSIVE",
            )
            actual = [pitch - w + delta, w - delta, h - delta]
            check(
                all(a <= v <= b for (a, b), v in zip(r["gap_length_width_um"], actual, strict=True)),
                "E_FINE_PASSIVE",
            )
            result[name] = dict(
                base, pads_um=[[x, y, w - delta, h - delta] for x, y, _, _ in base["pads_um"]]
            )
    return result


def declaration(d, src, root):
    b, material = d["board"], src.get("fine_stock")
    path = Path(root) / "library/laminate/fine.json"
    book = rb.reference(path)
    digest = rb.sha(path.read_bytes())
    check(
        isinstance(material, dict)
        and material.get("stock_provenance", {}).get("sha256") == digest == FINE_SHA256
        and book["schema"] == "FineThroughLaminateCandidates/1"
        and book["qualified"] is False
        and not {"stock", "stock_provenance", "drill_design", "laminate"}.intersection(src),
        "E_FINE_SOURCE",
    )
    sc, supplier = book["screen"], book["supplier"]
    catalog = book["sources"]
    # Each supplier parameter must travel with the appropriate published
    # table. Do not splice a registration or dimension from a second fab.
    from urllib.parse import urlparse

    check(
        {
            "wayst",
            "waycap",
            "wayadv",
            "wayqc",
            "waycv",
            "wayvip",
            "waycomp",
            "wayars",
            "waymask",
            "qorder",
            "qmask",
        }
        <= catalog.keys()
        and all(
            urlparse(x["url"]).hostname == "www.pcbway.com" and len(x["sha256"]) == 64 and x["locator"]
            for x in catalog.values()
        )
        and supplier["vendor"] == "PCBWay"
        and supplier["finish"] == "ENIG"
        and supplier["mask"] == "both"
        and supplier["class3_pth_um"] == 25
        and supplier["mask_offset_mil"] == 2,
        "E_FINE_TRACEABILITY",
    )
    service = book["service"]
    check(
        canonical(service) == canonical(CLASS3_SERVICE)
        and catalog[service["source"]]["url"] == "https://www.pcbway.com/HighQualityOrderOnline.aspx"
        and catalog[service["quality_reference"]]["url"] == "https://www.pcbway.com/oem/quality-control.html"
        and catalog[service["mask_reference"]]["url"]
        == "https://www.pcbway.com/blog/Engineering_Technical/Specifying_Solder_Mask.html",
        "E_ORDER_OFFER",
    )
    conditions = sc["inspection_basis"]["acceptance"]
    check(
        conditions["document"] == "IPC-6012F"
        and conditions["class"] == 3
        and conditions["agreement_below_pitch_um"] == 650
        and conditions["sections"] == ["3.4.2", "3.6.2.9", "3.7.1"],
        "E_PERFORMANCE_SCOPE",
    )
    draw = sc["artwork_inspection"]
    # Only the manufacturer's published dimensions rank candidates. The
    # relative guards below are additional incoming-product conditions.
    limits = dict(
        wall_min_um=max(supplier["class3_pth_um"], supplier["plating_min_um"]),
        min_trace_gap_nm=[
            max(a, b) * 25400
            for a, b in zip(
                supplier["inner_line_gap_mil"], supplier["outer_base_18_line_gap_mil"], strict=True
            )
        ],
        min_hole_gap_nm=supplier["min_drill_spacing_mil"] * 25400,
        min_hole_copper_nm=supplier["min_drill_to_copper_mil"] * 25400,
        finished_plus_minus_um=supplier["selected_pth_tolerance_um"],
        datum_axis_um=supplier["high_requirement_position_axis_um"],
        min_ring_um=max(supplier["recommended_outer_ring_um"], supplier["recommended_inner_ring_um"]),
        max_ring_loss_um=supplier["recommended_annular_reserve_um"][0],
        mask_edge_budget_nm=supplier["mask_expansion_bga_mil"] * 25400,
        min_web_um=80,
    )
    check(
        supplier["customer_standard"] is True
        and supplier["approved_lot"] is None
        and sc["inspection_accepted"] is None
        and canonical(draw) == canonical(limits) == canonical(b["rules"].get("artwork_inspection")),
        "E_ARTWORK_LIMITS",
    )
    target = material["reference_target_um"]
    check(type(target) is int and 0 < target <= 5000, "E_FINE_REFERENCE")
    compatible = []
    for row in book["choices"]:
        cu, h = row["copper_um"], row["dielectric_x2_um"]
        check(
            row["vendor"] == supplier["vendor"]
            and row["qualified"] is False
            and row["layers"] == len(cu) == len(h) + 1
            and cu == [35] * len(cu)
            and h == h[::-1]
            and row["dielectric_um"] == [(v + 1) // 2 for v in h]
            and int((sum(cu[1:-1]) + 2 * row["source_outer_base_um"] + sum(h) / 2 + 5) // 10 * 10)
            == row["laminated_board_um"],
            "E_FINE_TABLE",
        )
        if len(cu) != len(b["copper"]):
            continue
        for via in sc["through_options_um"]:
            tool, bore, land = via
            lo, hi = sc["nominal_wall_um"]
            low = bore - supplier["selected_pth_tolerance_um"]
            if (
                low >= max(sc["min_finished_via_um"], b["min_finished_um"])
                and land - tool >= 2 * (draw["min_ring_um"] + draw["max_ring_loss_um"])
                and tool + 2 * draw["max_ring_loss_um"]
                >= bore + draw["finished_plus_minus_um"] + 2 * draw["wall_min_um"]
                and (land - tool) / 2 >= 25.4 * supplier["nominal_via_ring_mil"]
                and (land - bore) / 2 > 25.4 * supplier["medium_outer_ring_finished_mil"]
                and max(lo, supplier["plating_min_um"]) <= (tool - bore) / 2 <= hi
                and (row["finished_board_um"] + row["finished_tolerance_um"]) / low
                <= supplier["maximum_aspect"]
            ):
                rank = abs(h[0] / 2 - target), land, bool(tool % sc["preferred_tool_step_um"]), tool
                compatible.append((rank, row, via))
    check(compatible, "E_FINE_SELECTION")
    transfer = src.get("mode") == "ddr_controller"
    _, row, via = min(compatible, key=lambda x: (x[0][0], not transfer and x[0][2], *x[0][1:]))
    want = dict(
        laminate=row,
        through_um=via,
        qualified=False,
        compatible=len(compatible),
        reference_target_um=target,
        stock_provenance=dict(sha256=digest, scope=book["scope"], source=book["source"]),
    )
    if transfer:
        _, _, guide = min(compatible, key=lambda x: (x[0][0], x[0][2], *x[0][1:]))
        selected = {p["mpn"] for p in b["parts"]} & sc["passive_art"].keys()
        want["fanout"] = dict(
            through_um=guide,
            floor_um=sc["rectangular_mask_floor_um"],
            shrink_um={k: sc["passive_art"][k]["shrink_um"] for k in selected},
        )
    check(canonical(material) == canonical(want), "E_FINE_SELECTION")
    fixed = any(
        land.get("vip_um")
        for part in b["parts"]
        for land in (part.get("package") or {}).get("lands", {}).values()
    )
    check(
        b["process"] == "ML"
        and b["copper"] == row["copper_um"]
        and b["dielectric"] == row["dielectric_um"]
        and b["through_um"] == via
        and b["line"] >= sc["line_gap_um"][0]
        and b["gap"] >= sc["line_gap_um"][1]
        and b["rules"].get("edge_um", 300) >= sc["edge_um"]
        and all(
            b["rules"].get(k) == sc[k]
            for k in ("ground_fill_width_um", "ground_pour_pitch_um", "probe_opening_um")
        )
        and b["rules"].get("pth_file_diameter") == ("plated_before_fill" if fixed else "finished")
        and not {"through_opening_um", "through_inspection"}.intersection(b["rules"]),
        "E_FINE_DECK",
    )
    binding = dict(sha256=digest, entry=row["entry"])
    check(canonical(b["rules"].get("artwork_source")) == canonical(binding), "E_ORDER_STOCK")
    return dict(
        stock=row,
        supplier=supplier,
        fine_screen=sc,
        compatible=len(compatible),
        sha256=digest,
        order=dict(stock=binding, laminate=row, service=service),
    )


def margins(
    design, profile, m, info, thermal, policy, ordinary, pressure, failed, risks, tol, package, public
):
    b = design["board"]
    stock, sup, sc = profile["stock"], profile["supplier"], profile["fine_screen"]
    ball = m["ball_geometry"]
    tool, bore, land = b["through_um"]
    low = bore - sup["selected_pth_tolerance_um"]
    copper = info["copper_fraction"]
    inner = [100 * copper[i] for i in range(2, stock["layers"])]
    check(len(copper) == stock["layers"] and all(0 < x <= 1 for x in copper.values()), "E_FINE_RESIDUAL")
    nominal = dict(
        line_um=m["min_trace_um"]
        - 25.4 * max(sup["outer_base_18_line_gap_mil"][0], sup["inner_line_gap_mil"][0]),
        clearance_um=m["min_copper_um"]
        - 25.4 * max(sup["outer_base_18_line_gap_mil"][1], sup["inner_line_gap_mil"][1]),
        edge_um=m["min_edge_um"] - sup["cnc_edge_min_um"],
        tool_ring_um=(land - tool) / 2 - 25.4 * sup["nominal_via_ring_mil"],
        pth_wall_um=(tool - bore) / 2 - sup["plating_min_um"],
        hole_to_copper_um=m["drill_foreign_clear_um"] - 25.4 * sup["min_drill_to_copper_mil"],
        drill_pair_um=m["hole_gap_um"] - max(policy["hole_gap"], 25.4 * sup["min_drill_spacing_mil"]),
        finished_um=low - max(sup["mechanical_min_finished_um"], b["min_finished_um"]),
        aspect_margin=min(policy["aspect_milli"] / 1000, sup["maximum_aspect"])
        - (stock["finished_board_um"] + stock["finished_tolerance_um"]) / low,
        green_dam_um=m["mask_dam_um"] - 25.4 * sup["green_dam_mil"],
        smt_width_um=m["min_smd_um"] - 25.4 * sup["min_smt_width_mil"],
        bga_diameter_um=ball["bga_pad_min_um"] - 25.4 * sup["min_bga_diameter_mil"],
        bga_pitch_um=ball["bga_pitch_min_um"] - sup["min_bga_pitch_um"],
        # Row 23 covers adjacent green lands. Apply the stricter IC rule
        # to all within-device lands. Ball fields have a separate opening.
        green_pad_spacing_um=ball["green_pad_spacing_um"] - 25.4 * sup["green_dam_medium_ic_spacing_mil"],
        device_spacing_um=ball["device_spacing_um"] - 25.4 * sup["ic_pad_spacing_mil"],
        mask_expansion_um=min(m["other_expansions_um"]) - 25.4 * sup["mask_expansion_mil"],
        bga_expansion_um=min(m["ball_expansions_um"]) - 25.4 * sup["mask_expansion_bga_mil"],
        mask_max_um=25.4 * sup["mask_expansion_max_mil"] - max(m["mask_expansions_um"]),
    )
    profile["supplier_nominal_margins"] = nominal
    failed.extend("SUPPLIER_" + k for k, v in nominal.items() if v < -tol)
    ordinary.update(
        inner_pp=min(inner) - stock["residual_inner_pct_min_exclusive"],
        balance_pp=sc["absolute_pair_difference_max_pp"] - max(x["absolute_pp"] for x in thermal),
    )
    if ordinary["inner_pp"] <= 0:
        failed.append("INNER_COPPER")
    if max(x["relative_to_max_pct"] for x in thermal) > sc["relative_pair_difference_max_pct"]:
        risks.append("COPPER_BALANCE_DENOMINATOR")
    if package is not None:
        spec = rb.read((Path(package) / "cam/process.json").read_bytes())
        drawing_margins(design, spec, profile, m, policy, public, ordinary, pressure, tol)
    check(all(map(isfinite, [*ordinary.values(), *pressure.values(), *nominal.values()])), "E_FINE_MARGINS")
    # Do not understate a published shop window. The general service
    # permits offsets that violate this art. An explicit performance
    # drawing (a different ordering condition) must bind every barrel,
    # including any pre-fill stage. It cannot certify delivery or yield.
    if package is None:
        risks.extend(["UNVERIFIED_RELATIVE_REGISTRATION", "UNVERIFIED_MASK_REGISTRATION"])
        return
    evidence = profile["inspection"]
    # A direction-independent joint bound is a condition on delivered
    # distances; a bore at its upper size and maximum position errors
    # relative to the pad cannot be accepted independently. Record the
    # feasible interval at both bore limits, on *every* construction.
    ranges = []
    for item in evidence["features"]:
        tool, bore, outer = item["drill_um"]
        limits = evidence["limits"]
        minimum = limits["min_ring_um"]
        radial = min((outer - tool) / 2 - minimum, limits["max_ring_loss_um"])
        over = limits["finished_plus_minus_um"]
        clearances = [
            (tool + 2 * radial - f - 2 * limits["wall_min_um"]) / 2 for f in (bore - over, bore, bore + over)
        ]
        ranges.append(
            dict(
                drill_um=item["drill_um"],
                count=item["count"],
                bore_um=[bore - over, bore, bore + over],
                available_radial_loss_after_min_wall_um=clearances,
            )
        )
    if not ranges or min(min(row["available_radial_loss_after_min_wall_um"]) for row in ranges) <= 0:
        failed.append("NO_REGISTRATION_RESERVE")
    evidence["bore_corners"] = ranges
    # Additional guards are backed only by the procurement requirement.
    # They do not change any public limit or remove the ordinary failure.
    for name in (
        "inspected_local_web_um",
        "inspected_contact_um",
        "inspected_pad_um",
        "inspected_foreign_um",
        "inspected_tent_um",
        "inspected_hole_copper_um",
        "inspected_hole_gap_um",
        "etched_line_um",
        "etched_gap_um",
        "inspected_nominal_finished_ring_um",
    ):
        if ordinary[name] <= tol:
            failed.append("NO_POSITIVE_RESERVE_" + name)
    evidence["conditional_design"] = "FAIL" if failed or any(v < -tol for v in ordinary.values()) else "PASS"
    # The service specifies the *result*, not the accuracy of independent
    # machines. Require a verified performance order and a nonempty JOINT
    # design window, even at both extremes of the finished opening. Empty
    # or unbound schedules must never inherit the headline IPC class.
    joint_window(profile, policy, m, ordinary, evidence, failed, risks, tol)


def drawing_margins(design, spec, profile, m, policy, public, ordinary, pressure, tol):
    """Test every drilled feature against one delivered drawing. No lot data is inferred."""
    from collections import Counter

    b, sup, stock = design["board"], profile["supplier"], profile["stock"]
    fixed = Counter(
        tuple(dims[2:])
        for part in b["parts"]
        for land in (part.get("package") or {}).get("lands", {}).values()
        for dims in land.get("vip_um", [])
    )
    rb.artwork_check(spec, b, fixed=fixed)
    order = spec["artwork_inspection"]["order"]
    check(
        canonical({k: v for k, v in order.items() if k != "coverage"}) == canonical(profile["order"]),
        "E_ORDER_SCHEDULE",
    )
    limits = spec["artwork_inspection"]["limits"]
    check(canonical(limits) == canonical(profile["fine_screen"]["artwork_inspection"]), "E_ARTWORK_LIMITS")
    expected = Counter({(True, *key): count for key, count in fixed.items()})
    routed = sum(len(r["vias"]) for r in design["routes"])
    check(routed > 0, "E_ARTWORK_COUNT")
    expected[(False, *b["through_um"])] = routed
    cuts = Counter()
    for row in spec["drill_table"]:
        h = row["hole"]
        check(
            h["drill"] == "through"
            and h["first"] == 1
            and h["last"] == len(b["copper"])
            and not h["nfp"]
            and h["backdrill"] is None
            and type(h["vip"]) is bool
            and h["filled"] is h["capped"] is h["vip"]
            and 2 * h["plate"] == h["tool"] - h["finished"]
            and 2 * row["annulus_um"] == h["land"] - h["tool"],
            "E_ARTWORK_BARREL",
        )
        cuts[(h["vip"], h["tool"], h["finished"], h["land"])] += 1
    check(cuts == expected, "E_ARTWORK_COUNT")
    growth = limits["finished_plus_minus_um"]
    wall = max(sup["plating_min_um"], limits["wall_min_um"])
    minimum = max(
        b["min_finished_um"], sup["mechanical_min_finished_um"], 1000 * public["min_finished_via_mm"]
    )
    max_depth = stock["finished_board_um"] + stock["finished_tolerance_um"]
    aspect = min(policy["aspect_milli"] / 1000, sup["maximum_aspect"])
    ring = max(policy["ring"], limits["min_ring_um"])
    loss = limits["max_ring_loss_um"]
    mask = limits["mask_edge_budget_nm"] / 1000
    shift = hypot(limits["datum_axis_um"], limits["datum_axis_um"])
    overlay = 25.4 * sup["mask_offset_mil"]
    features = []
    for (vip, tool, bore, land), count in sorted(cuts.items()):
        # Bound the loss of the worst relative edge distance including all
        # registration, etch, tool diameter variation and measurement error.
        # At the top bore limit both wall minima still have to fit. Enforcing
        # only an annular width on the nominal drawing cannot establish this.
        low = bore - growth
        check(low > 0, "E_ARTWORK_BORE")
        margins = dict(
            bore_min_um=low - minimum,
            nominal_wall_um=(tool - bore) / 2 - wall,
            nominal_finished_ring_um=(land - bore) / 2 - 25.4 * sup["medium_outer_ring_finished_mil"],
            aspect=aspect - max_depth / low,
            nominal_ring_um=(land - tool) / 2 - 25.4 * sup["nominal_via_ring_mil"],
            ring_um=(land - tool) / 2 - loss - ring,
            max_bore_with_walls_um=(tool + 2 * loss - bore - growth - 2 * wall) / 2,
        )
        features.append(dict(count=count, via_in_pad=vip, drill_um=[tool, bore, land], margins=margins))
        for name, v in margins.items():
            key = "inspected_" + name
            ordinary[key] = min(ordinary.get(key, v), v)
        key = "supplier_tool_ring_before_layer_registration_um"
        pressure[key] = min(pressure.get(key, land), (land - tool) / 2 - shift - ring)
    line, gap = [1000 * x for x in public["minimum_trace_gap_mm"]]
    # The edge guard for a hole is relative to actual copper, the mask
    # guard is relative to the actual surface. Independent holes can close
    # in opposite directions. A web is also inspected directly, since two
    # edges may move relative to each other even on the same phototool.
    line_spec, gap_spec = (
        max(25.4 * a, 25.4 * c)
        for a, c in zip(sup["inner_line_gap_mil"], sup["outer_base_18_line_gap_mil"], strict=True)
    )
    ordinary.update(
        etched_line_um=m["min_trace_um"] - 2 * policy["etch"] - max(line, line_spec),
        etched_gap_um=m["min_copper_um"] - 2 * policy["etch"] - max(gap, gap_spec),
        inspected_hole_copper_um=m["drill_foreign_clear_um"]
        - loss
        - max(gap, 25.4 * sup["min_drill_to_copper_mil"]),
        inspected_hole_gap_um=m["hole_gap_um"]
        - 2 * loss
        - max(policy["hole_gap"], 25.4 * sup["min_drill_spacing_mil"]),
        inspected_tent_um=m["min_tent_clear_um"] - loss - mask,
        inspected_foreign_um=m["mask_foreign_clear_um"] - mask,
        inspected_pad_um=min(m["mask_expansions_um"]) - mask,
        inspected_web_um=m["mask_dam_um"]
        - max(limits["min_web_um"], policy["mask_bridge"], 25.4 * sup["green_dam_mil"]),
    )
    # Signed customer instructions must be present in the actual CAM,
    # declared in the board, and independently matched to the same book.
    rule = spec["artwork_inspection"]["procurement"]
    declared = profile["fine_screen"]["inspection_basis"]["acceptance"]
    check(
        rule["class_requested"] == declared["class"]
        and rule["criteria"] == declared["sections"]
        and rule["performance_reference"] == declared["document"]
        and rule["compliance_claimed"] is False
        and spec["copper_um"] == b["copper"]
        and spec["dielectric_um"] == b["dielectric"]
        and spec["review_only"] is True
        and spec["policy"] == policy
        and limits["finished_plus_minus_um"] == sup["selected_pth_tolerance_um"]
        and limits["datum_axis_um"] == sup["high_requirement_position_axis_um"]
        and limits["min_ring_um"] >= max(sup["recommended_outer_ring_um"], sup["recommended_inner_ring_um"])
        and limits["wall_min_um"] >= sup["class3_pth_um"]
        and limits["mask_edge_budget_nm"] >= 1000 * (policy["registration"] + policy["etch"])
        and not b.get("npth")
        and len(b["copper"]) == stock["layers"],
        "E_PERFORMANCE_SCOPE",
    )
    contacts = design["contacts"]
    check(
        contacts
        and all(
            c["contact"] == "probe" and c["copper_um"] > 0 and c["layer"] in (1, len(b["copper"]))
            for c in contacts
        ),
        "E_DRAWING_CONTACTS",
    )
    min_probe = min(c["opening_um"] - c["copper_um"] for c in contacts) / 2
    # A displacement shared by one mask does not shrink the web. Test
    # the two local edge deviations independently, with the full policy
    # allowance retained for global registration.
    common_mode = policy["registration"]
    nonrigid = mask - common_mode
    web = max(limits["min_web_um"], policy["mask_bridge"], 25.4 * sup["green_dam_mil"])
    ordinary.update(
        inspected_contact_um=min_probe - mask,
        inspected_local_web_um=m["mask_dam_um"] - 2 * nonrigid - web,
        inspected_registration_um=nonrigid - policy["etch"],
    )
    # Row 18 concerns finished width as a percentage. Never interpret
    # the 4/4 mil artwork capability as a guarantee of finished line width.
    fraction = sup["standard_line_deviation_pct"] / 100
    pressure.update(
        supplier_line_um=m["min_trace_um"] * (1 - fraction) - line,
        supplier_mask_pad_um=min(m["mask_expansions_um"]) - overlay,
        supplier_mask_foreign_um=m["mask_foreign_clear_um"] - hypot(overlay, overlay),
    )
    outside = sorted(k for k, v in pressure.items() if k.startswith("supplier_") and v < -tol)
    profile["inspection"] = dict(
        scope="performance_order_design_only",
        features=features,
        limits=limits,
        coverage=order["coverage"],
        agreement_below_pitch_um=declared["agreement_below_pitch_um"],
        agreement_received=None,
        actual_conformance="UNKNOWN",
        ordinary_tolerances=dict(status="FAIL" if outside else "UNKNOWN", conflicts=outside),
        required_output=dict(
            performance=declared,
            via_layer_sites=sum(cuts.values()) * stock["layers"],
            contact_count=len(contacts),
            shared_mask_shift_um=common_mode,
            additional_edge_variation_um=nonrigid,
            actual_web_min_um=web,
        ),
        supplier_approval=None,
        joint_process_capability="UNKNOWN",
        lot_measurement=None,
        production_release=False,
    )


def joint_window(profile, policy, m, ordinary, evidence, failed, risks, tol):
    """Construct a sufficient set of *relative* errors for a conforming article.

    Finished sizes and the relative displacements are NOT independent.
    For any bore b take the actual hole diameter as b + twice the wall.
    Let each wall be in [minimum, minimum+2r], the drill centre and a
    layer's land independently move by r on each axis about a common
    datum, and charge full etch loss. This consumes, radially, at most
        abs((b+2*wall_min-tool)/2) + 2r + 2 sqrt(2) r + etch.
    A common datum shift cancels only from RELATIVE distances. Inspection
    still limits both absolute axes. Opposing holes and mask edges are
    bounded separately. This is a nonempty-set proof, not a prediction
    of machine errors, approval by the supplier, or a yield estimate.
    """
    q = evidence["limits"]
    coverage = evidence["coverage"]
    nr = sum(k["count"] for k in evidence["features"])
    layers = profile["stock"]["layers"]
    check(
        coverage["annulus_layer_sites"] == nr * layers
        and coverage["before_cap"] == sum(k["count"] for k in evidence["features"] if k["via_in_pad"])
        and coverage["before_tent"] == nr - coverage["before_cap"] > 0
        and coverage["mask_faces"] == [1, layers]
        and coverage["bore_count"] == nr
        and coverage["reject_missing_site"] is True
        and coverage["common_mask_shift_um"] == policy["registration"]
        and coverage["copper_edge_um"] == policy["etch"]
        and evidence["agreement_below_pitch_um"] == 650
        and evidence["agreement_received"] is None
        and evidence["supplier_approval"] is evidence["lot_measurement"] is None
        and evidence["production_release"] is False,
        "E_ORDER_SCOPE",
    )
    offer = profile.get("order", {}).get("service")
    if canonical(offer) != canonical(CLASS3_SERVICE):
        risks.extend(["UNVERIFIED_RELATIVE_REGISTRATION", "UNVERIFIED_MASK_REGISTRATION"])
        return
    check(type(policy["etch"]) is int and policy["etch"] > 0, "E_ORDER_ETCH")
    cases = []
    for feat in evidence["features"]:
        tool, bore, land = feat["drill_um"]
        loss = min(q["max_ring_loss_um"], (land - tool) / 2 - max(q["min_ring_um"], policy["ring"]))
        radii = []
        for d in (bore - q["finished_plus_minus_um"], bore, bore + q["finished_plus_minus_um"]):
            growth = abs(d + 2 * q["wall_min_um"] - tool) / 2
            free = loss - growth - policy["etch"]
            # Round the *allowed* distance down to integer nm. Condition
            # on measured bore including its own reported uncertainty.
            radius = min(q["datum_axis_um"] * 1000, int((1000 * free) // (2 + 2 * hypot(1, 1))))
            consumed = growth + policy["etch"] + (2 + 2 * hypot(1, 1)) * radius / 1000
            check(consumed <= loss + tol, "E_ORDER_INTERVAL")
            radii.append(dict(bore_um=d, residual_radial_um=free, independent_axis_nm=radius))
        cases.append(dict(drill_um=feat["drill_um"], count=feat["count"], bounds=radii))
    # Full common shift on each face, with independent local edges in
    # both directions. Mask limits apply to actual copper, not the film.
    common = policy["registration"]
    web = evidence["required_output"]["actual_web_min_um"]
    max_mask = min(
        min(m["mask_expansions_um"]),
        m["mask_foreign_clear_um"],
        m["min_tent_clear_um"] - q["max_ring_loss_um"],
        ordinary["inspected_contact_um"] + q["mask_edge_budget_nm"] / 1000,
        common + (m["mask_dam_um"] - web) / 2,
    )
    spare = 1000 * max_mask - q["mask_edge_budget_nm"]
    r = min(k["independent_axis_nm"] for f in cases for k in f["bounds"])
    # Additional design conditions never remove the published ordinary
    # offset failures or imply an actual as-manufactured registration.
    if r <= 0:
        failed.append("EMPTY_RELATIVE_HOLE_WINDOW")
    if spare <= tol or q["mask_edge_budget_nm"] <= 1000 * (common + policy["etch"]):
        failed.append("EMPTY_RELATIVE_MASK_WINDOW")
    evidence["joint_design"] = dict(
        status="FAIL" if failed or any(v < -tol for v in ordinary.values()) else "PASS",
        service=offer["board_spec"],
        relative_hole_bounds=cases,
        minimum_axis_nm=r,
        formula="bore+2*wall; wall in [min,min+2r]; two independent XY layer/drill offsets +/-r; full etch; actual datum per axis still required",
        actual_mask_edge_ceiling_nm=int(1000 * max_mask),
        extra_mask_allowance_nm=int(spare),
        scope="Sufficient design window on accepted output only. No supplier accuracy, approval, measurement or yield inferred.",
    )


def receiving_rejects(window, feature, observations):
    """Evaluate one set of *bounded* feature measurements, never synthetic lot approval.

    Distances are nm. Each observation must contain its own expanded uncertainty.
    This is a rejection predicate, not a model of any fabricator's yield.
    """
    q = window["limits"]
    tool, bore, land = feature["drill_um"]
    # Requirements on measured output from the procurement drawing. Do
    # not rely on opposite offsets cancelling, or a nominal wall only.
    tests = dict(
        bore=((bore - q["finished_plus_minus_um"]) * 1000, (bore + q["finished_plus_minus_um"]) * 1000),
        datum_x=(-q["datum_axis_um"] * 1000, q["datum_axis_um"] * 1000),
        datum_y=(-q["datum_axis_um"] * 1000, q["datum_axis_um"] * 1000),
        wall=(q["wall_min_um"] * 1000, None),
        ring=(max(q["min_ring_um"] * 1000, (land - tool) * 500 - q["max_ring_loss_um"] * 1000), None),
        relative_hole_edge=(None, q["max_ring_loss_um"] * 1000),
        hole_copper=(q["min_hole_copper_nm"], None),
        hole_gap=(q["min_hole_gap_nm"], None),
        trace=(q["min_trace_gap_nm"][0], None),
        gap=(q["min_trace_gap_nm"][1], None),
        mask_edge=(None, q["mask_edge_budget_nm"]),
        mask_web=(q["min_web_um"] * 1000, None),
        pad_clear=(0, None),
        foreign_clear=(1, None),
        hole_cover=(1, None),
    )
    check(set(tests) == set(observations), "E_RECEIVING_MISSING")
    rejected = []
    for name, (low, high) in tests.items():
        value, uncertainty = observations[name]
        check(type(value) is int and type(uncertainty) is int and uncertainty > 0, "E_RECEIVING_PRECISION")
        if (
            (low is not None and value - uncertainty < low)
            or (high is not None and value + uncertainty > high)
            or (low is None and value < 0)
        ):
            rejected.append(name)
    return rejected


def receiving_controls(design, spec, profile, metrics, public, bad, mutate):
    """Challenge one-nanometre boundary errors; results are not production observations."""
    from copy import deepcopy

    actual = {}
    drawing_margins(design, spec, profile, metrics, spec["policy"], public, actual, {}, 1e-7)
    window = profile["inspection"]
    # Drive the design calculation itself past the limit, separately
    # from the synthetic metrology predicate. Re-use the actual table,
    # public minima, masks and supplier data for this workpiece.
    policy = spec["policy"]
    q = window["limits"]
    for field, key in (
        ("mask_foreign_clear_um", "inspected_foreign_um"),
        ("mask_dam_um", "inspected_local_web_um"),
        ("min_tent_clear_um", "inspected_tent_um"),
        ("drill_foreign_clear_um", "inspected_hole_copper_um"),
        ("hole_gap_um", "inspected_hole_gap_um"),
        ("min_trace_um", "etched_line_um"),
        ("min_copper_um", "etched_gap_um"),
    ):
        changed = dict(metrics)
        changed[field] -= actual[key] + 0.001
        result = {}
        drawing_margins(design, spec, deepcopy(profile), changed, policy, public, result, {}, 1e-7)
        check(result[key] < -0.000999 and actual[key] > 0, "E_UNDETECTED_EDGE", field)
        bad["measured_boundary_" + key] = "Counterexample: " + key + " < 0 at one nm below bound"
    for name in ("service", "hole", "mask"):
        change = deepcopy(profile)
        review = change["inspection"]
        failed, risks = [], []
        if name == "service":
            change["order"]["service"] = dict(CLASS3_SERVICE, board_spec="IPC 6012 Class 2")
        if name == "hole":
            # A nonnegative nominal ring but no room at the largest bore.
            review["limits"]["max_ring_loss_um"] = (
                review["limits"]["finished_plus_minus_um"] // 2 + policy["etch"]
            )
        if name == "mask":
            review["limits"]["mask_edge_budget_nm"] = 1000 * (policy["registration"] + policy["etch"])
        joint_window(change, policy, metrics, actual, review, failed, risks, 1e-7)
        expected = dict(
            service=["UNVERIFIED_RELATIVE_REGISTRATION", "UNVERIFIED_MASK_REGISTRATION"],
            hole=["EMPTY_RELATIVE_HOLE_WINDOW"],
            mask=["EMPTY_RELATIVE_MASK_WINDOW"],
        )
        check(failed + risks == expected[name], "E_DOMAIN_ACCEPTED", name)
        bad["joint_" + name] = ", ".join(failed + risks)
    for n, kind in enumerate(window["features"]):
        tool, bore, land = kind["drill_um"]
        q = window["limits"]
        # Analytic stress points in the inspector's domain. Use a positive
        # error bound. Never write these as an observed value in the package.
        case = dict(
            bore=bore * 1000,
            datum_x=0,
            datum_y=0,
            wall=q["wall_min_um"] * 1000 + 1000,
            ring=(land - tool) * 500 - 2000,
            relative_hole_edge=2000,
            hole_copper=round(metrics["drill_foreign_clear_um"] * 1000),
            hole_gap=round(metrics["hole_gap_um"] * 1000),
            trace=round(metrics["min_trace_um"] * 1000),
            gap=round(metrics["min_copper_um"] * 1000),
            mask_edge=1000,
            mask_web=round(metrics["mask_dam_um"] * 1000),
            pad_clear=round(min(metrics["mask_expansions_um"]) * 1000),
            foreign_clear=round(metrics["mask_foreign_clear_um"] * 1000),
            hole_cover=round(metrics["min_tent_clear_um"] * 1000),
        )
        case = {k: (v, 500) for k, v in case.items()}
        check(not receiving_rejects(window, kind, case), "E_RECEIVING_DOMAIN")
        for name, x in dict(
            bore=(bore - q["finished_plus_minus_um"]) * 1000,
            datum_x=q["datum_axis_um"] * 1000,
            datum_y=-q["datum_axis_um"] * 1000,
            wall=q["wall_min_um"] * 1000,
            relative_hole_edge=q["max_ring_loss_um"] * 1000,
            ring=q["min_ring_um"] * 1000,
            mask_edge=q["mask_edge_budget_nm"],
            mask_web=q["min_web_um"] * 1000,
            pad_clear=0,
            foreign_clear=1,
            hole_cover=1,
            gap=q["min_trace_gap_nm"][1],
            trace=q["min_trace_gap_nm"][0],
            hole_copper=q["min_hole_copper_nm"],
            hole_gap=q["min_hole_gap_nm"],
        ).items():
            # The centre value alone looks acceptable. The upper or lower
            # bound violates one requirement by exactly one nanometre.
            test = dict(case)
            test[name] = (x, 1)
            refused = receiving_rejects(window, kind, test)
            check(refused == [name], "E_INTERVAL_ACCEPTED", name)
            bad[f"synthetic_{n}_{name}"] = "Synthetic interval outside limits: " + refused[0]
        partial = deepcopy(case)
        del partial["datum_y"]
        mutate(
            f"synthetic_{n}_missing",
            "E_RECEIVING_MISSING",
            lambda: receiving_rejects(window, kind, partial),
            bad,
        )
        invalid = dict(case, ring=(case["ring"][0], 0))
        mutate(
            f"synthetic_{n}_unbounded",
            "E_RECEIVING_PRECISION",
            lambda: receiving_rejects(window, kind, invalid),
            bad,
        )
