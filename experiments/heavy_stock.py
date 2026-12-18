"""Independently bind a declared heavy-copper through stack, before M09 grading."""
from math import ceil, hypot, isfinite
from pathlib import Path

import readback_034 as rb
from carrier_physical_061 import canonical, check


def _selection(b, book):
    """Rebuild the ranked, unchanged drill options. Ties select the last pair."""
    sup, screen = book["supplier"], book["screen"]
    layers = b["copper"]
    check(
        ((b["process"] == "ML" and layers == [70] * 6)
         or (b["process"] == "ML23" and layers in ([70, 35, 35, 70], [70] * 4)))
        and book["schema"] == "ThroughLaminateCandidates/1"
        and book["qualified"] is False and sup["vendor"] == "APTPCB"
        and book["source"] == book["sources"]["stack"]["url"]
        and all(book["sources"][k]["url"] == "https://aptpcb.com/en/" + path
                for k, path in (("stack", "pcb/multi-layer-laminated-structure"),
                                ("capabilities", "capabilities/rigid-pcb"),
                                ("drilling", "pcb/pcb-drilling"))),
        "E_HEAVY_SCOPE",
    )
    # Reviewed metric and mil columns disagree slightly. Keep both and take
    # the more restrictive bound for the even integer routing grid.
    lines = sup["finished_line_gap_um"]
    mils = sup["finished_line_gap_mil"]
    check(
        lines == [150, 150] and mils == [6, 6] and sup["ring_mil"] == 7
        and sup["finished_hole_range_um"] == [150, 6500] and sup["maximum_aspect"] == 10
        and sup["pth_position_tolerance_um"] == 50 and sup["finished_board_tolerance_percent"] == 10
        and sup["finished_via_diameter_tolerance_um"] is None
        and sup["ordinary_hole_wall_limits_um"] is None and sup["residual_inner_scope"] is None
        and screen["line_gap_um"] == [2 * ceil(max(u, 25.4 * m) / 2) for u, m in zip(lines, mils)]
        and screen["nominal_radial_tool_ring_um"] == ceil(25.4 * sup["ring_mil"])
        and screen["trace_to_edge_um"] == 400 and screen["mask_expansion_min_um"] == 50
        and screen["relative_pair_difference_max_pct"] == 15
        and [screen[k] for k in ("tool_plus_um", "finished_plus_minus_um", "xy_each_um",
                                 "radial_loss_um", "retained_tool_ring_um")] == [75, 76, 50, 15, 50],
        "E_HEAVY_LIMITS",
    )
    check(type(b["min_finished_um"]) is int and 0 < b["min_finished_um"] <= 3000,
          "E_HEAVY_FINISHED")
    seen, fits = set(), []
    options = screen["through_options_um"]
    check(len({tuple(x) for x in options}) == len(options), "E_HEAVY_OPTIONS")
    for stock in book["choices"]:
        key = (stock["vendor"], stock["layers"], stock["entry"])
        check(key not in seen, "E_HEAVY_DUPLICATE")
        seen.add(key)
        if stock["copper_um"] != layers or stock["vendor"] != sup["vendor"]:
            continue
        core = stock["dielectric_um"]
        base = stock["source_outer_base_um"]
        pressed = sum(core) + sum(layers[1:-1]) + 2 * base
        lo, hi = stock["residual_inner_pct_min_exclusive"], stock["residual_inner_pct_max_inclusive"]
        check(
            stock["qualified"] is False and stock["layers"] == len(layers) == len(core) + 1
            and all(type(v) is int and 0 < v <= 4000 for v in core)
            and core == core[::-1] and 0 < base <= layers[0]
            and 10 * int((pressed + 5) // 10) == stock["laminated_board_um"]
            and 10 * stock["finished_tolerance_um"] == stock["finished_board_um"]
            and stock["finished_board_um"] >= stock["laminated_board_um"]
            and (lo or 0) < stock["residual_inner_target_pct"] <= (100 if hi is None else hi)
            and (lo, hi) in ((60, None), (40, 60), (None, 40)),
            "E_HEAVY_SCHEDULE",
        )
        if b["planes"] and hi is not None:
            continue
        for tool, bore, land in options:
            check(all(type(v) is int for v in (tool, bore, land))
                  and 0 < bore < tool < land <= 5000, "E_HEAVY_OPTION")
            free = bore - b["min_finished_um"] - 76
            least = max(tool + 75, bore + 76) + 2 * (50 + 15) + ceil(2 * hypot(50, 50))
            if (free >= 0 and land - tool >= 2 * screen["nominal_radial_tool_ring_um"]
                    and land >= 10 * ceil(least / 10)):
                fits.append(((free, land - tool), stock, [tool, bore, land]))
    check(fits, "E_HEAVY_NO_FIT")
    _, row, through = max(reversed(fits), key=lambda r: r[0])
    return row, through, len(fits)


def declaration(d, source, root):
    from process_window_052 import project_drill

    b = d["board"]
    path = Path(root) / "library/laminate/heavy.json"
    data = path.read_bytes()
    digest = rb.sha(data)
    check(digest == path.with_suffix(".sha256").read_text().strip(), "E_REFERENCE", path)
    book = rb.read(data)
    if len(b["copper"]) == 4:
        path = path.with_name("four_heavy.json")
        raw = path.read_bytes()
        ext = rb.read(raw)
        check(ext["process_sha256"] == digest and ext["source"] == book["source"]
              and ext["schema"] == "ThroughLaminateExtension/1" and ext["qualified"] is False
              and rb.sha(raw) == path.with_suffix(".sha256").read_text().strip(), "E_HEAVY_PARENT")
        digest = rb.sha(raw)
        book.update(choices=ext["choices"], scope=ext["scope"])
        stock = source["source"]["material"]
        check(b["copper"] == source["source"]["copper_um"] == d["source"]["copper_um"]
              and all(source[k] == stock[k] == d[k] for k in
                      ("laminate", "stock_provenance", "drill_design")), "E_HEAVY_SOURCE")
    else:
        stock = source["stock"]
        check(isinstance(stock, dict) and not any(k in source for k in
              ("laminate", "stock_provenance", "drill_design")), "E_HEAVY_SOURCE")
    row, through, count = _selection(b, book)
    screen = book["screen"]
    plan = stock["drill_design"]
    expected = dict(laminate=row, drill_design=plan, line_gap_um=screen["line_gap_um"],
                    edge_um=screen["trace_to_edge_um"], compatible=count, qualified=False,
                    stock_provenance=dict(source=book["source"], scope=book["scope"], sha256=digest))
    check(canonical(stock) == canonical(expected), "E_HEAVY_BIND")
    check(
        b["dielectric"] == row["dielectric_um"] and b["through_um"] == through
        and b["rules"].get("edge_um") == screen["trace_to_edge_um"]
        and all(b[k] >= t for k, t in zip(("line", "gap"), screen["line_gap_um"])),
        "E_HEAVY_DECK",
    )
    check(
        set(plan) == {"from_um", "through_um", "tool_plus_um", "finished_plus_um",
                      "position_axis_um", "ring_um", "edge_loss_um", "minimum_um",
                      "before_margin_um", "margin_um", "basis"}
        and plan["basis"] == "Independent artwork envelope, not a manufacturer guarantee"
        and plan["edge_loss_um"] == screen["radial_loss_um"]
        and project_drill(dict(through_um=through), stock) == through,
        "E_DRILL_DESIGN",
    )
    return dict(sha256=digest, stock=row, compatible=count, supplier=book["supplier"],
                screen=screen, stock_provenance=expected["stock_provenance"],
                qualified=False, production_verified=False,
                unverified=[k for k,v in book["supplier"].items() if v is None],
                scope="Nominal data review only. Joint tolerances, plating, fit and lot acceptance unverified.")


def margins(b, profile, details, info, thermal, policy, ordinary, stressed, failed, risks, tol):
    """Keep the vendor table, artwork window and declared pressure cases separate."""
    row, sup, rules = profile["stock"], profile["supplier"], profile["screen"]
    tool, bore, land = b["through_um"]
    check(policy["ring"] == rules["retained_tool_ring_um"] and bore > 76, "E_HEAVY_POLICY")
    hole_min, hole_max = sup["finished_hole_range_um"]
    thickness = row["finished_board_um"]
    vendor = dict(
        trace_um=details["min_trace_um"] - sup["finished_line_gap_um"][0],
        spacing_um=details["min_copper_um"] - sup["finished_line_gap_um"][1],
        trace_mil_column_um=details["min_trace_um"] - 25.4 * sup["finished_line_gap_mil"][0],
        spacing_mil_column_um=details["min_copper_um"] - 25.4 * sup["finished_line_gap_mil"][1],
        hole_size_um=min(bore - hole_min, hole_max - bore),
        diametral_difference_um=land - bore - 25.4 * sup["ring_mil"],
        aspect_margin=sup["maximum_aspect"] - thickness / bore,
    )
    profile["supplier_nominal_margins"] = vendor
    failed.extend("SUPPLIER_" + k for k, v in vendor.items() if v < -tol)
    copper = info["copper_fraction"]
    check(set(copper) == set(range(1, row["layers"] + 1)) and
          all(type(v) in (int, float) and isfinite(v) and 0 < v <= 1 for v in copper.values()),
          "E_HEAVY_COPPER")
    inner = [100 * copper[i] for i in range(2, row["layers"])]
    low, high = row["residual_inner_pct_min_exclusive"], row["residual_inner_pct_max_inclusive"]
    ordinary.update(
        annulus_um=(land - tool) / 2 - rules["nominal_radial_tool_ring_um"],
        edge_um=details["min_edge_um"] - rules["trace_to_edge_um"],
        mask_dam_um=details["mask_dam_um"] - 100,
        foreign_um=details["mask_foreign_clear_um"] - 75,
        drill_pair_um=details["hole_gap_um"] - policy["hole_gap"],
        drill_foreign_um=details["drill_foreign_clear_um"] - b["gap"],
        balance_pp=15 - max(k["absolute_pp"] for k in thermal),
    )
    if low is not None:
        ordinary["inner_pp"] = min(inner) - low
        if ordinary["inner_pp"] <= 0:
            failed.append("INNER_COPPER")
    if high is not None:
        ordinary["inner_upper_pp"] = high - max(inner)
        if ordinary["inner_upper_pp"] < 0:
            failed.append("INNER_COPPER")
    if min(details["mask_expansions_um"]) < rules["mask_expansion_min_um"]:
        risks.append("EXPANSION_BELOW_50UM")
    if any(z["relative_to_max_pct"] > rules["relative_pair_difference_max_pct"] for z in thermal):
        risks.append("COPPER_BALANCE_DENOMINATOR")
    stressed["aspect_margin"] = min(policy["aspect_milli"]/1000, sup["maximum_aspect"]) - (
        thickness + row["finished_tolerance_um"]) / (bore - rules["finished_plus_minus_um"])
    check(all(isfinite(v) for v in (*ordinary.values(), *stressed.values(), *vendor.values())),
          "E_HEAVY_NUMBER")
    failed.extend("PRESSURE_" + k for k, v in stressed.items() if v < -tol)
