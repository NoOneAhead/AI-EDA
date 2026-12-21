"""Projection only. A bridge search or a projected screen grants no release."""

from math import ceil, isclose

from interface_erc_062 import dft_edits, spread_check, bus
from usb_review_046 import check


def width_policy(b, routes):
    """A sole GND widening map. The history check must also match all indices."""
    g = b["ground"]
    w = b["rules"].get("width_um", {})
    power = b["rules"].get("power")
    local = [r for r in routes if r.get("width_um")]
    if not w and not power and not local:
        return False
    check(
        w == {g: b["line"]}
        and power
        and power["neck_max_um"] == 0
        and len(power["paths"]) == 1
        and power["paths"][0]["net"] == g
        and power["paths"][0]["vias"] == 1
        and len(b["coupled"]) == 1
        and g not in b["coupled"][0]["nets"]
        and not b["rules"].get("pair_width_um")
        and not b["rules"].get("clearance")
        and len(b["copper"]) == 4
        and b["planes"] == {"2": g, "3": g}
        and len(local) == 1
        and local[0]["net"] == g,
        "invalid return policy",
    )
    for key, width in local[0]["width_um"].items():
        check(
            key.isascii()
            and key.isdecimal()
            and str(int(key)) == key
            and int(key) < len(local[0]["lines"])
            and local[0]["lines"][int(key)][2] == 4
            and type(width) is int
            and width == power["spread_max_um"]
            and b["line"] <= width <= 1600
            and width % 2 == 0,
            "unbound local width",
        )
    return True


def coverage_ledger(log, size):
    """Check the search arithmetic. Physical coverage is still measured from CAM."""
    def delta(row):
        a, b = row["fill"]
        check(all(type(x) in (int, float) and 0 < x <= 1 for x in (a, b)), "bridge fill")
        d = abs(a - b)
        expected = dict(board_pp=100*d, denser_pct=100*d/max(a, b),
                        lighter_pct=100*d/min(a, b), mean_pct=200*d/(a+b))
        check(row["all_within_15"] is (d <= 0.15 * min(a, b))
              and all(isclose(row[k], v, rel_tol=1e-12, abs_tol=1e-12)
                      for k, v in expected.items()), "bridge coverage")
        return d

    best, selected = delta(log["before"]), None
    for trial in log["search"]:
        if "after" in trial and (d := delta(trial["after"])) < best:
            best, selected = d, trial
    a, b = log["before"]["fill"]
    x, y = log["after"]["fill"]
    check(selected is not None and selected["after"] == log["after"]
          and selected["bridges"] == len(log["bridges"])
          and a == x and y > b
          and isclose(log["added_area_mm2"], (y-b)*size[0]*size[1]/1e6, rel_tol=1e-12),
          "bridge area ledger")
    sensitivity = log["sensitivity"]
    if sensitivity.get("status") == "unknown":
        check(bool(sensitivity.get("reason")), "missing sensitivity reason")
    else:
        check(sensitivity.get("fine") == log["after"], "stale bridge sensitivity")


def replay(src, design, access, policy):
    """Recover exactly the no-probe, no-bridge circuit for the surface replay."""
    from shapely.geometry import LineString, Point

    b, result = src["board"], src["result"]
    log = src.get("ground_bridge")
    wide = width_policy(b, result["routes"])
    check(width_policy(design["board"], design["routes"]) == wide, "probe width drift")
    check(("before_surface" in src) == wide, "orphan bridge input")
    if not log:
        check(not wide and "ground_bridge" not in src, "missing bridge report")
        return None
    check(
        src["electrical"].get("topology") == "bus_ldo_io"
        and log["changed"] is wide,
        "bridge scope",
    )
    sol = dict(result, board=b, surface=log, outer_fill=src["outer_fill"])
    if wide:
        sol["before_surface"] = src["before_surface"]
    info = spread_check(design, dict(solution=sol), dict(balance_ground=True))
    if not wide:
        return info
    coverage_ledger(log, b["size"])
    before = sol["before_surface"]
    winner = src["usb_repair"]["history"][-1]
    check(
        before["key"] == winner["before_surface_key"] != result["key"]
        and src["outer_fill"]["after_sha256"] == info["before"]
        and not any(r.get("width_um") for r in before["routes"])
        and log["status"] == "candidate_requires_cold_audit",
        "bridge prefix",
    )
    check(access["routes"] == design["routes"], "different probe copper")
    dft_edits(dict(solution=sol), access)
    # Exclude the actual L4 pair and all of its through lands from the new
    # coplanar ground, including the ends of the folded launch. Distances are
    # between unreduced artwork outlines, not centreline to centreline.
    scale = max(1.0, *(c["dielectric_scale"] for c in src["link"]["corners"]))
    guard = max(
        b["gap"] + 50, ceil(8 * scale * b["dielectric"][2]) + 2 * policy["etch"]
    )
    seen = []
    for r in result["routes"]:
        if r["net"] in b["coupled"][0]["nets"]:
            seen.extend((Point(v["at"]), v["land"] / 2) for v in r["vias"])
            seen.extend(
                (LineString([a, z]), b["line"] / 2)
                for a, z, layer in r["lines"]
                if layer == 4
            )
    back = next(r for r in result["routes"] if r["net"] == b["ground"])
    if not seen:
        (pair,) = b["coupled"]
        check(pair["transitions"] == pair["max_stub_um"] == 0
              and {r["net"] for r in result["routes"] if r["net"] in pair["nets"]
                   and not r["vias"] and r["lines"] and all(l == 1 for _,_,l in r["lines"])}
              == set(pair["nets"]) and all(back["lines"][int(i)][2] == 4 for i in back["width_um"]),
              "unbound surface traces or bridge layer")
    margin = min((
        LineString(back["lines"][int(i)][:2]).distance(shape)
        - radius
        - width / 2
        - guard
        for i, width in back["width_um"].items()
        for shape, radius in seen
    ), default=None)
    check(margin is None or margin >= -1e-8, "new coplanar ground in differential corridor")
    return dict(
        info,
        guard_um=guard,
        guard_margin_um=margin,
        original_board=before["key"],
        source_routes=bus.canonical(sol["routes"]),
    )


def manufacturing(src, design, access, policy, pins, corners):
    """Bind the pre-bridge board key and material scenarios to the independent CAM review."""
    if "before_surface" in src:
        before = src["before_surface"]
        check(bus.canonical([before["board"], policy, pins]) == before["key"], "bridge board key")
        # The pre-probe solver summary omits conditions and pairs after
        # a copper edit. Bind that summary to its own revision, and read
        # the complete conditions from both final orientation audits.
        report = src["result"]["link"]
        screens = src["usb_repair"]["screens"]
        check(report["board_key"] == src["result"]["key"]
              and report["routes_sha256"] == bus.canonical(src["result"]["routes"])
              and report.get("conditions", src["link"]) == src["link"]
              and [s["orientation"] for s in screens] == ["primary","reverse"]
              and src["link"] == design["link"]
              and all(s["audit"]["link"]["conditions"] == src["link"]
                      and s["audit"]["link"]["routes_sha256"] == bus.canonical(design["routes"])
                      and s["audit"]["link"]["board_key"] == s["selected"]["key"]
                      for s in screens)
              and bus.canonical(src["link"]["corners"]) == bus.canonical(corners),
              "bridge dielectric corners")
    return replay(src, design, access, policy)
