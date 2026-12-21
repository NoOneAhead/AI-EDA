"""Offline evidence replay for the integrated controller profile.

No board generation, field solve or acceptance decision. Use after the shared
request, package, manifest, retention and sheet identity checks.
"""

from copy import deepcopy
from math import isclose
from pathlib import Path

from buck_copper import before_access
from common_024 import read, sha
from compose_review_050 import norm
from delivery_042 import json_hash as stamp
from ether_parts_040 import read as load
from peer_origin_061 import need
from usb_parts_032 import rejects


def resolved(d, root):
    """Derived sheet input only. No substitutions in the hashed deck."""
    parts = load(Path(root) / "library/hdi/parts23.json", True)
    board = d["board"]
    fixed = []
    for p in board["parts"]:
        if p.get("package") is None:
            need(p["mpn"] in parts, "unresolved built-in part")
            p = p | {"package": parts[p["mpn"]]}
        pkg = p["package"]
        need(isinstance(pkg,dict) and pkg.get("sites") and pkg.get("lands"), "invalid package")
        fixed.append(p)
    return d | {"board": board | {"parts": fixed}}


def envelope(spec, discrete=False):
    def bounds(v):
        z = spec[v]
        return [z - z * spec["tolerance"], z + z * spec["tolerance"]]

    e, u = bounds("ether_ohm"), bounds("usb_ohm")
    return dict(
        full_trunk=True,
        max_delay_ps=1000,
        max_skew_ps=50,
        min_ohm=min(e[0], u[0]),
        max_ohm=max(e[1], u[1]),
        pair_ohm=dict(DP=u, TX_P=e, RX_P=e, **(dict(MT_P=e,MR_P=e) if discrete else {})),
        corners=[
            dict(er=x, dielectric_scale=y, etch_um=z, mesh_um=3.25)
            for x, y, z in ((4.1, 1.0, 0), (4.25, 0.96, -1), (3.95, 1.04, 1))
        ],
    )


def verify_sections(board, routes, report, *, access):
    """Independent arithmetic on saved fields. No field solve or qualification."""
    from math import dist, floor, sqrt
    from usb_repair_046 import path, sections
    from usb_review_046 import pin_xy
    from usb_signal import paired as overlap
    from wire_guard_060 import same

    row = report["link"]
    metrics = row["metrics"]
    nets = {r["net"]: r for r in routes}
    points = pin_xy(board)
    n = len(board["copper"])
    need(
        row["status"] == "pass"
        and report["open"] == []
        and same(row["levels"], {"geometry": 0, "impedance": 3, "delay": 1})
        and (
            set(report) == {"link", "ok", "open"}
            if access
            else report["geometry_drc"] is True
            and report["qualified"] is False
            and same(
                report["coupled"],
                [
                    p["geometry"] | {k: p[k] for k in ("stubs", "stub_um", "stub_returns")}
                    for p in row["pairs"]
                ],
            )
        ),
        "inconsistent native link verdict",
    )
    for spec, pair in zip(board["coupled"], row["pairs"], strict=True):
        width = board["rules"].get("pair_width_um", {}).get(spec["nets"][0], board["line"])
        spans = []
        for i, net in enumerate(spec["nets"]):
            r = nets[net]
            via = r["vias"]
            need(not r.get("width_um"), "unexpected controller width override")
            a, z = (points[end[i]] for end in spec["pins"])
            stubs = pair["stubs"][i]
            need(all(points[t["pin"]][:2] == tuple(t["at_um"]) for t in stubs), "controller stub terminal")
            tap = (*stubs[0]["tap_um"], stubs[0]["layer"]) if stubs else a
            try:
                trunk = path(r, a, z, tap)
                need(
                    all((*t["tap_um"], t["layer"]) in {xy for edge in trunk for xy in edge} for t in stubs),
                    "controller stub off trunk",
                )
            except (KeyError, AssertionError) as ex:
                raise ValueError("invalid controller tree") from ex
            length = sum(floor(dist(x, y) + 0.5) for x, y in trunk if x[2] == y[2])
            lead = sum(floor(dist(x, y) + 0.5) for x, y, _ in r["lines"]) - length
            need(
                all(v["first"] == 1 and v["last"] == n for v in via)
                and len(via) == spec["transitions"] == sum(x[2] != y[2] for x, y in trunk)
                and type(pair["stub_um"][i]) is int
                and sum(t["length_um"] for t in stubs) == lead
                and 0 <= lead == pair["stub_um"][i] <= spec["max_stub_um"]
                and pair["geometry"]["length_um"][i]
                == length + len(via) * (sum(board["dielectric"]) + sum(board["copper"])),
                "invalid controller trunk or stub",
            )
            spans.append(trunk)
        layers = [sections(spans[i], spans[1 - i]) for i in (0, 1)]
        expected = set(layers[0]) | set(layers[1])
        by_layer = sorted({k[0] for k in expected})
        paired_by_layer = {}
        for k in by_layer:
            groups = [[(a, z) for a, z in branch if a[2] == z[2] == k] for branch in spans]
            paired_by_layer[k] = min(overlap(groups[i], groups[1 - i], spec["pitch"]) for i in (0, 1))
        need(sum(paired_by_layer.values()) == pair["geometry"]["coupled_um"] > 0, "controller coupled length")
        for case, corner in zip(pair["corners"], row["conditions"]["corners"], strict=True):
            full = case["full_trunk"]
            need(
                type(case["index"]) is int
                and type(case["skew_ps"]) in (int, float)
                and type(full["skew_ps"]) in (int, float),
                "controller scalar type",
            )
            vertical = sum(board["dielectric"]) * corner["dielectric_scale"] + sum(board["copper"])
            base = spec["transitions"] * vertical * sqrt(corner["er"]) / 299.792458
            t, u = [base] * 2, [base] * 2
            actual = {(v["layer"], v["pitch_um"]): v for v in full["sections"]}
            need(
                len(actual) == len(full["sections"]) and set(actual) == expected, "controller span inventory"
            )
            for coord, v in actual.items():
                need(
                    type(v["field_residual_inf"]) in (float, int)
                    and 1 <= v["delay_s_m"] * 299792458 <= sqrt(corner["er"])
                    and v["estimate"] == ("parallel" if coord[1] else "twice_isolated")
                    and len(v["length_um"]) == 2,
                    "controller span velocity",
                )
                for i, branch in enumerate(layers):
                    length = branch.get(coord, 0)
                    need(isclose(length, v["length_um"][i], abs_tol=1e-6), "controller span length")
                    t[i] += 1e6 * length * v["delay_s_m"]
            need([a["layer"] for a in case["sections"]] == by_layer, "controller layers")
            for v in case["sections"]:
                s, layer, paired = v["section"], v["layer"], v["coupled_um"]
                need(
                    s["width_um"] == width - 2 * corner["etch_um"]
                    and s["gap_um"] + s["width_um"] == spec["pitch"]
                    and v["mesh_um"] == s["mesh_um"] == corner["mesh_um"]
                    and type(v["field_residual_inf"]) in (int, float)
                    and 0 <= v["field_residual_inf"] <= 1e-9
                    and s["er"] == corner["er"]
                    and s["copper_um"] == board["copper"][layer - 1]
                    and type(paired) in (int, float)
                    and paired == paired_by_layer[layer]
                    and isclose(v["diff_ohm"], 2 * v["odd_ohm"])
                    and (not paired or pair["range_ohm"][0] <= v["diff_ohm"] <= pair["range_ohm"][1])
                    and all(1 <= v[k] * 299792458 <= sqrt(corner["er"]) for k in ("odd_s_m", "single_s_m")),
                    "invalid paired section",
                )
                for i, branch in enumerate(layers):
                    length = sum(d for (k, _), d in branch.items() if k == layer)
                    need(
                        0 <= paired <= length and isclose(length, v["length_um"][i], abs_tol=1e-6),
                        "controller layer length",
                    )
                    u[i] += 1e6 * (paired * v["odd_s_m"] + (length - paired) * v["single_s_m"])
            for delay, given in ((t, full), (u, case)):
                need(
                    all(isclose(a, z, abs_tol=1e-6) for a, z in zip(delay, given["delay_ps"], strict=True)),
                    "controller delay integral",
                )
    cases = [c for p in row["pairs"] for c in p["corners"]]
    for items, m, full in (
        (cases, metrics, False),
        ([c["full_trunk"] for c in cases], metrics["full_trunk"], True),
    ):
        impedance = [v["diff_ohm"] for c in items for v in c["sections"] if full or v["coupled_um"]]
        need(
            type(m["failed_pair_corners"]) is int
            and m["failed_pair_corners"] == 0
            and m["diff_range_ohm"] == [min(impedance), max(impedance)]
            and m["max_delay_ps"] == max(max(c["delay_ps"]) for c in items)
            and m["max_skew_ps"] == max(c["skew_ps"] for c in items)
            and (not full or m["section_count"] == len(impedance)),
            "controller metrics",
        )


def link_controls(src, root):
    """Reject contradictions in signed-looking successes without replaying the solver."""
    base = src["refinement"]["result"]
    sol = src["solution"]
    board = resolved(sol, root)["board"]
    prefix = ("link", "pairs", 0)
    corner = prefix + ("corners", 0)
    trunk = corner + ("full_trunk",)
    span = trunk + ("sections", 0)
    field = corner + ("sections", 0)
    paired_idx = next(
        i for i, x in enumerate(base["link"]["pairs"][0]["corners"][0]["sections"]) if x["coupled_um"] > 0
    )
    metrics = ("link", "metrics", "full_trunk", "failed_pair_corners")
    stale = "inconsistent native link verdict"
    rejected = []
    for label, path, value, reason in (
        ("drc", ("geometry_drc",), False, stale),
        ("drc_type", ("geometry_drc",), 1, stale),
        ("qualified", ("qualified",), True, stale),
        ("status", ("link", "status"), "fail", stale),
        ("failures", metrics, 1, "controller metrics"),
        ("failure_type", metrics, False, "controller metrics"),
        ("delay", trunk + ("delay_ps",), [0, 0], "controller delay integral"),
        ("velocity", span + ("delay_s_m",), -1, "controller span velocity"),
        ("residual", field + ("field_residual_inf",), 1.0, "invalid paired section"),
        ("residual_type", span + ("field_residual_inf",), False, "controller span velocity"),
        ("impedance", field + ("diff_ohm",), 0, "invalid paired section"),
        ("overlap", corner + ("sections", paired_idx, "coupled_um"), 0, "invalid paired section"),
        ("length", span + ("length_um", 0), -1, "controller span length"),
        ("stub", prefix + ("stub_um", 0), -1, stale),
    ):
        changed = deepcopy(base)
        row = changed
        for k in path[:-1]:
            row = row[k]
        row[path[-1]] = value
        need(
            rejects(lambda: verify_sections(board, sol["routes"], changed, access=False)) == reason,
            "incorrect controller link diagnostic " + label,
        )
        rejected.append("link_" + label)
    return rejected


def meshes(board, routes, key, link, coarse, fine, evidence, *, dft=False):
    """Check source geometry and reduce all sections, not only the best pair."""
    copper = stamp(routes)
    for report, step in ((coarse, 1), (fine, 0.5)):
        verify_sections(board, routes, report, access=dft and report is coarse)
        row = report["link"]
        want = link | dict(corners=[c | dict(mesh_um=c["mesh_um"] * step) for c in link["corners"]])
        need(
            report["ok"] is row["ok"] is True
            and not report["open"]
            and row["board_key"] == key
            and row["routes_sha256"] == copper
            and row["conditions"] == want
            and row["model_error_bound"] is None
            and row["qualified"] is row["protocol"] is row["measured"] is False,
            "link conditions, revisions or scope",
        )
    peak = relative = residual = 0.0
    spare = float("inf")
    n = 0
    for pair, a, b in zip(board["coupled"], coarse["link"]["pairs"], fine["link"]["pairs"], strict=True):
        k = pair["nets"][0]
        width = board["rules"].get("pair_width_um", {}).get(k, board["line"])
        lo, hi = link["pair_ohm"][k]
        need(
            pair["nets"] == a["nets"] == b["nets"]
            and pair["pins"] == a["endpoints"] == b["endpoints"]
            and a["range_ohm"] == b["range_ohm"] == [lo, hi],
            "link endpoints or target",
        )
        for i, (corner, ca, cb) in enumerate(
            zip(link["corners"], a["corners"], b["corners"], strict=True)
        ):
            for case in (ca, cb):
                t = case["full_trunk"]
                z = [v["diff_ohm"] for v in t["sections"]]
                need(
                    case["index"] == i
                    and case["ok"] is t["ok"] is True
                    and not case["failures"]
                    and not t["failures"]
                    and t["diff_range_ohm"] == [min(z), max(z)]
                    and lo <= min(z) <= max(z) <= hi
                    and all(
                        0 <= m["skew_ps"] <= link["max_skew_ps"]
                        and len(m["delay_ps"]) == 2
                        and isclose(abs(m["delay_ps"][0] - m["delay_ps"][1]), m["skew_ps"], abs_tol=1e-9)
                        and all(0 <= y <= link["max_delay_ps"] for y in m["delay_ps"])
                        for m in (t, case)
                    ),
                    "missing or failing whole-trunk corner",
                )
            for x, y in zip(ca["full_trunk"]["sections"], cb["full_trunk"]["sections"], strict=True):
                j, ref = x["layer"] - 1, x["reference_layer"] - 1
                w = width - 2 * corner["etch_um"]
                need(
                    j in (0, len(board["copper"]) - 1)
                    and abs(ref - j) == 1
                    and board["planes"][str(ref + 1)] == board["ground"]
                    and all(x[f] == y[f] for f in ("layer", "pitch_um", "length_um", "reference_layer")),
                    "section geometry or reference changed",
                )
                for section, factor in ((x, 1), (y, 0.5)):
                    cross = section["section"]
                    need(
                        cross["width_um"] == w
                        and cross["er"] == corner["er"]
                        and cross["copper_um"] == board["copper"][j]
                        and isclose(
                            cross["height_um"],
                            board["dielectric"][min(j, ref)] * corner["dielectric_scale"],
                        )
                        and cross.get("gap_um", 0) == (x["pitch_um"] - w if x["pitch_um"] else 0)
                        and section["mesh_um"] == cross["mesh_um"] == factor * corner["mesh_um"]
                        and 0 <= section["field_residual_inf"] <= 1e-9,
                        "section or residual",
                    )
                    residual = max(residual, section["field_residual_inf"])
                z = y["diff_ohm"]
                delta = abs(z - x["diff_ohm"])
                n += 1
                spare = min(spare, z - lo - delta, hi - z - delta)
                peak = max(peak, delta)
                relative = max(relative, delta / z)
    m = evidence["mesh"]
    need(
        evidence["ok"] is m["refined_link_ok"] is True
        and n == m["sections"] > 0
        and m["relative_limit"] == 0.01
        and m["residual_limit"] == 1e-9
        and relative <= 0.01
        and spare >= 0
        and all(
            isclose(m[k], v, rel_tol=1e-10, abs_tol=1e-15)
            for k, v in dict(
                max_delta_ohm=peak,
                margin_after_delta_ohm=spare,
                max_relative=relative,
                residual_inf=residual,
            ).items()
        ),
        "mesh reduction",
    )
    return m


def rejected_bypass(loss, src, board, root):
    """No probe check has been spent on this already disconnected or overlong L1 supply."""
    from compose_review_050 import top
    from usb_review_046 import pin_xy

    cap, lead = loss["cap"], loss["lead"]
    parts = src["schematic"]["bom"]
    branches = src["review"]["power"]["branches"]
    regs = [row for row in branches if (cap, lead) == ("C" + row["id"] + ".1", "U" + row["id"] + ".3")]
    need(len(regs) == 1 and regs[0]["regulator"] == parts[lead.split(".")[0]]
         and regs[0]["input_hf"] == parts[cap.split(".")[0]], "rejected bypass BOM")
    mpn = regs[0]["regulator"]
    (rule,) = load(Path(root) / "library/power/devices" / (mpn + ".json"), True)["constraints"]["bypass"]
    run = loss["run"]
    nets = src["schematic"]["nets"]
    need(
        type(loss["checks"]) is int and loss["checks"] == 0
        and all(len(loss[k]) == 64 and all(t in "0123456789abcdef" for t in loss[k])
                for k in ("base_key", "routes"))
        and run["net"] == rule["pin"] and {cap, lead} <= set(nets[run["net"]])
        and run["lines"] and run["probe"] is None, "rejected bypass copper",
    )
    xy = pin_xy(board)
    try:
        actual = top(run, tuple(xy[cap][:2]), tuple(xy[lead][:2]))
    except ValueError as failure:
        need(str(failure) == "missing explicit top path", "rejected bypass path error")
    else:
        need(actual > rule["trace_um"], "discarded a valid top path")


def stages(src, d, idx, review, root):
    from link_optimize_042 import integrity
    from wire_guard_060 import same

    start, opt, end = src["initial"], src["optimization"], src["solution"]
    raw, trial, chosen = start["solution"], start["candidate"], opt["candidate"]
    req, plate = src["request"], src["placement"]
    process = load(Path(root) / "library/hdi/index.json", True)["entries"][raw["board"]["process"]]

    def key(board):
        return stamp([board, process, raw["pins"]])

    b = raw["board"]
    need(
        stamp(req) == src["revision"]
        and plate["board"] == start["route_request"]["board"] == b
        and plate["key"] == raw["key"] == key(b)
        and raw["revision"] == stamp([raw["key"], raw["routes"]])
        and raw["ok"] is raw["geometry_drc"] is True
        and not raw["open"]
        and b["rules"]["near"] == req["placement"]["near"]
        and b["coupled"] == [dict(group=None, min_length=0) | p for p in req["board"]["coupled"]]
        and all(b[k] == v for k, v in req["board"].items() if k not in ("parts", "rules", "coupled"))
        and all(b["rules"][k] == v for k, v in req["board"]["rules"].items())
        and all(
            norm(p) == norm({k: v for k, v in q.items() if k not in ("at", "rot")})
            for p, q in zip(req["board"]["parts"], b["parts"], strict=True)
        ),
        "controller placement or input drift",
    )
    link = src["link"]
    need(
        {k: v for k, v in link.items() if k != "basis"} == envelope(idx["base_spec"], "line_interface" in src["review"])
        and link == trial["link"] == chosen["link"] == d["link"]
        and link == opt["source_audit"]["link"]["conditions"]
        and opt["source_audit"]["link"]["board_key"] == raw["key"]
        and opt["source_audit"]["link"]["routes_sha256"] == stamp(raw["routes"])
        and trial["routes"] == raw["routes"]
        and start["link_ok"] is start["audit"]["ok"]
        and trial["board"] == b | {"dielectric": trial["board"]["dielectric"]},
        "changed controller constraints",
    )
    attempts = src["trials"]
    allowance = 120000
    if "fine_stock" in src:
        clocks = {k for k,v in src["schematic"]["mux"]["assigned"].items() if v["function"] == "ETH_REF_CLK"}
        need(len(clocks)==1 and all(b["rules"]["priority"][k]==2 for k in clocks),
             "missing clock routing priority")
    order = (("reserve", None), ("channel", None), ("channel", 12500 if "fine_stock" in src else 10000))
    for j, (row, (mode, n)) in enumerate(zip(attempts, order)):
        budget = allowance // (len(order) - j)
        loss = row.get("discarded")
        need(type(row["ok"]) is bool and row["ok"] == (not row["open"])
             and type(row["expanded"]) is int and type(row["connected"]) is int,
             "invalid routing status")
        if j + 1 == len(attempts):
            need("discarded" not in row, "selected rejected route")
        elif row["ok"]:
            need(isinstance(loss, dict) and loss.get("stage") in ("link", "power_access", "input_bypass"),
                 "unexplained routed variant")
            if loss["stage"] == "input_bypass":
                need(loss["routes"] != stamp(chosen["routes"]), "reused rejected bypass")
                rejected_bypass(loss, src, resolved({"board": b}, root)["board"], root)
            elif loss["stage"] == "power_access":
                need(type(loss["budget"]) is int and loss["budget"] == budget
                     and type(loss["checks"]) is int and 0 <= loss["checks"] <= budget
                     and all(len(loss[k]) == 64 and all(t in "0123456789abcdef" for t in loss[k])
                             for k in ("base_key", "routes"))
                     and loss["routes"] != stamp(chosen["routes"])
                     and loss["status"] == "missing_access"
                     and loss["missing"] and sorted(loss["missing"]) == sorted(loss["blocked"])
                     and set(loss["missing"]) <= set(d["required_access"])
                     and ("budget" not in loss["blocked"].values() or loss["checks"] > 0)
                     and all(x in ("budget", "no_anchor", "search_exhausted", "tip_too_large",
                                   "locked_or_matched", "retain_inaccessible_probe")
                             for x in loss["blocked"].values()), "invalid probe rejection")
                allowance -= loss["checks"]
            else:
                need(isinstance(loss.get("reason"), str) and loss["reason"], "missing link rejection")
        else:
            need("discarded" not in row, "probe run on incomplete route")
        need(
            (row["mode"], row["bin"]) == (mode, n)
            and len(set(row["open"])) == len(row["open"]) == len(raw["routes"]) - row["connected"]
            and set(row["open"]) <= set(d["schematic"]["nets"])
            and 0 < row["expanded"] <= (b["budget"] or 20000) * len(raw["routes"]),
            "invalid routing attempt",
        )
    need(
        1 <= len(attempts) <= 3
        and attempts[-1]["ok"] is True
        and attempts[-1]["expanded"] == raw["expanded"]
        and start["route_request"]["bus_access"] == attempts[-1]["mode"]
        and start["route_request"].get("mixed_bin_um") == attempts[-1]["bin"]
        and attempts[-1]["connected"] == raw["connected"] == len(raw["routes"])
        and idx["earlier_attempts"]
        == attempts[:-1]
        + [
            dict(
                stage="stack_search",
                selected=start["selected"],
                holds=start["holds"],
                optimization_attempts=opt["evaluated"],
            )
        ],
        "missing controller attempts",
    )
    need(1 <= len(start["stacks"]) <= 5, "empty stack search")
    wanted = b["dielectric"][0]
    left, right = wanted * 4 // 5, wanted * 6 // 5
    complete = False
    for row in start["stacks"]:
        z = b["dielectric"].copy()
        need(not complete and row["height_um"] == wanted, "stack search history")
        under = over = 0.0
        for pair, claimed in zip(b["coupled"], row["ranges"], strict=True):
            lo, hi = link["pair_ohm"][pair["nets"][0]]
            a, c = claimed["ohm"]
            need(
                0 < a <= c and claimed["nets"] == pair["nets"] and claimed["limit"] == [lo, hi],
                "stack pair range",
            )
            under = max(under, 1 - a / lo)
            over = max(over, c / hi - 1)
        worst = max(under, over)
        need(
            isclose(worst, row["max_violation_fraction"]) and not (row["ok"] and worst > 0),
            "stack deviation",
        )
        if under > over:
            left = wanted + 1
        else:
            right = wanted - 1
        wanted = (left + right) // 2
        complete = worst == 0 or left > right
        z[4] += z[0] + z[-1] - 2 * row["height_um"]
        z[0] = z[-1] = row["height_um"]
        need(
            row["board_key"] == key(b | dict(dielectric=z))
            and row["routes_sha256"] == stamp(raw["routes"]),
            "stack revision",
        )
    if "fine_stock" in src:
        need(len(start["stacks"]) == 1 and b["dielectric"] == trial["board"]["dielectric"]
             == chosen["board"]["dielectric"] == d["board"]["dielectric"]
             == src["fine_stock"]["laminate"]["dielectric_um"], "manufacturing stack changed")
    else:
        need(complete or len(start["stacks"]) == 5, "truncated stack search")
    best = min(start["stacks"], key=lambda r: (not r["ok"], r["max_violation_fraction"]))
    need(
        start["selected"] == best | dict(connected=raw["connected"], expanded=raw["expanded"])
        and best["board_key"] == key(trial["board"]) == start["audit"]["link"]["board_key"]
        and best["ok"] is start["link_ok"]
        and best["routes_sha256"] == start["audit"]["link"]["routes_sha256"],
        "unbound stack selection",
    )
    # Only the original and selected stack have full saved native reports.
    for stack, saved in ((start["stacks"][0], opt["source_audit"]), (best, start["audit"])):
        row = saved["link"]
        ranges = []
        for pair in row["pairs"]:
            spans = [s["diff_ohm"] for c in pair["corners"] for s in c["full_trunk"]["sections"]]
            need(spans, "empty historical stack")
            ranges.append(dict(nets=pair["nets"], limit=pair["range_ohm"], ohm=[min(spans), max(spans)]))
        need(saved["geometry_drc"] is True and saved["open"] == []
             and saved["ok"] is row["ok"] is stack["ok"]
             and row["status"] == ("pass" if stack["ok"] else "fail")
             and row["conditions"] == link and ranges == stack["ranges"]
             and saved["qualified"] is row["qualified"] is row["protocol"] is row["measured"] is False,
             "inconsistent stack audit")
    try:
        integrity(dict(board=b, routes=raw["routes"], link=link), chosen)
    except AssertionError as exc:
        raise ValueError(str(exc)) from exc
    pre = key(chosen["board"])
    log = opt["history"]
    need(
        opt["ok"] is True
        and opt["changed"] is (not opt["source_ok"])
        and opt["measured"] is opt["qualified"] is opt["protocol"] is False
        and 1 <= len(log) == opt["evaluated"] <= 9
        and log[0]["source"] is True
        and log[0]["key"] == raw["key"]
        and log[0]["routes"] == stamp(raw["routes"])
        and all(row["ok"] is False for row in log[:-1])
        and opt["selected"] == log[-1]
        and log[-1]["key"] == pre
        and log[-1]["routes"] == stamp(chosen["routes"]),
        "unbound controller optimization",
    )
    import surface_review

    route = start["route_request"]
    request = dict(op="solve", solver="mixed", board=b, bus_access=attempts[-1]["mode"],
                   bus_prune=True, surface_taps=True, surface_repair=True, detail=True)
    if attempts[-1]["bin"] is not None:
        request["mixed_bin_um"] = attempts[-1]["bin"]
    need(same(route, request)
         and isinstance(raw["diagnostic"].get("surface_taps"), list)
         and isinstance(raw["diagnostic"].get("surface_repair"), dict), "missing controller surface evidence")
    surface = surface_review.audit(b, raw)
    if "cut" in src["schematic"]["mux"]:
        need("surface_forks" in raw["diagnostic"] and raw["diagnostic"].get("pre_tap_sha256") == surface["before_taps_sha256"],
             "initial copper before local edits")
    initial_mesh = meshes(
        resolved(chosen, root)["board"], chosen["routes"], pre, link, opt["audit"], opt["refined_audit"], log[-1]
    )
    probe = end["dft"]
    board = end["board"]
    stage = before_access(end, bends=True)
    candidate = review["candidate"]
    need(probe["status"] == candidate["status"] == "geometry_pass"
         and probe["blocked"] == candidate["blocked"] == {}
         and probe["before_missing"] == sorted(e["net"] for e in probe["added"])
         and type(probe["cold_rejections"]) is type(probe["drill_rejections"]) is int
         and 0 <= probe["cold_rejections"] <= 128
         and 0 <= probe["drill_rejections"] <= probe["checks"] - len(probe["added"]) - probe["cold_rejections"]
         and same(probe["drill_pressure_audit"], candidate["drill_pressure_audit"])
         and candidate["before_missing"] == candidate["missing"] == []
         and candidate["checks"] == candidate["cold_rejections"] == candidate["drill_rejections"] == 0
         and probe["search_reserve_um"] == candidate["search_reserve_um"]
             == probe["fixture"]["position_um"] + process["registration"],
         "inconsistent controller probe history")
    need(
        chosen["board"] | {"probes": board["probes"]} == board
        and list(stage.values()) == chosen["routes"]
        and pre == probe["base_key"]
        and probe["ok"] is True
        and probe["open"] == probe["missing"] == []
        and probe["fixture"]["drill_pressure"] == {"xy_each_um": 50, "tool_plus_um": 75}
        and type(probe["checks"]) is type(probe["budget"]) is int
        and 0 < probe["checks"] <= probe["budget"] == budget
        and probe["qualified"] is probe["measured"] is False
        and probe["board"] is probe["routes"] is None
        and probe["link"] == review["candidate"]["link"] == link
        and probe["nets"]
        == src["required_access"]
        == review["candidate"]["nets"]
        == d["required_access"]
        and probe["contacts"] == d["contacts"] == review["candidate"]["contacts"]
        and probe["fixture"] == src["fixture"] == d["fixture"]
        and not review["candidate"]["added"]
        and probe["verification"] == review["candidate"]["verification"]
        and board == d["board"] == review["candidate"]["board"]
        and end["routes"] == d["routes"] == review["candidate"]["routes"]
        and end["key"] == d["key"] == key(board) == src["key"] == probe["key"]
        and end["status"] == "geometry_only"
        and end["ok"] is True
        and not end["open"],
        "final DFT or board drift",
    )
    fine = src["refinement"]
    final = meshes(
        resolved(end, root)["board"], end["routes"], d["key"], link, probe["verification"], fine["result"], fine["check"], dft=True
    )
    summary = src["signal_check"]
    need(
        summary == idx["signal_check"]
        and final == summary["mesh"]
        and summary["ok"] is True
        and summary["qualified"] is summary["measured"] is summary["protocol"] is False
        and summary["board_key"] == d["key"]
        and summary["routes_sha256"] == stamp(d["routes"]),
        "link evidence transfer",
    )
    return dict(
        original=raw["key"],
        tuned=pre,
        final=d["key"],
        routes_sha256=stamp(d["routes"]),
        surface=surface,
        pre_probe_mesh=initial_mesh,
        post_probe_mesh=final,
        probes=len(probe["contacts"]),
        probe_checks=120000 - allowance + probe["checks"],
        limits="Saved sections and revision binding only. No independent field solve, process or protocol confirmation.",
    )


def installed(root, src, d, review):
    """Select only signed, unambiguous revisions for actual installed MPNs."""
    library = Path(root) / "library"
    index = library / "hdi/revisions.json"
    registry = load(index, True)
    baseline = load(index.with_name("parts23.json"), True)
    need(registry["schema"] == "PackageRevisions/1", "controller package registry")
    sch = src["schematic"]
    bom = sch["bom"]
    need(d["schematic"] == {k: sch[k] for k in ("bom", "nets", "nc")}, "controller schematic projection")
    choices, signed = {}, {}
    for mpn in sorted(set(bom.values()) & registry["entries"].keys()):
        versions = registry["entries"][mpn]
        need(len(versions) == 1, "ambiguous installed package")
        (name,) = versions
        rule = versions[name]
        need(
            rule["base_sha256"] == stamp(baseline[mpn])
            and rule["source_sha256"] == baseline[mpn]["source"]["sha256"],
            "stale controller package",
        )
        choices[mpn] = name
        signed[mpn] = rule["package_sha256"]
    need(
        choices and src.get("package_revisions") == d.get("package_revisions") == choices,
        "controller revision selection",
    )
    for board in (
        src["request"]["board"],
        src["placement"]["board"],
        src["initial"]["solution"]["board"],
        src["initial"]["candidate"]["board"],
        src["optimization"]["candidate"]["board"],
        src["solution"]["board"],
        d["board"],
        review["candidate"]["board"],
    ):
        need(
            len(board["parts"]) == len(bom) and {p["id"]: p["mpn"] for p in board["parts"]} == bom,
            "installed material drift",
        )
        for site in board["parts"]:
            mpn = site["mpn"]
            pkg = site.get("package") or {}
            rev = pkg.get("source", {}).get("footprint_revision")
            need(
                rev == choices.get(mpn) and (mpn not in signed or stamp(pkg) == signed[mpn]),
                "controller footprint drift " + site["id"],
            )
    bus = library / "can485/parts.json"
    book = load(bus, True)
    term = book["interfaces"]["termination"]
    shunt = book["accessories"][term["accessory"]]
    header = book["parts"][term["jumper"]]["parameters"]
    n = sch.get("accessory_count")
    nets = sch["nets"]
    need(
        sch.get("accessory") == term["accessory"]
        and type(n) is int
        and n == 1
        and term["accessory"] not in bom.values()
        and bom["RT"] == term["resistor"]
        and bom["JTERM"] == term["jumper"] == shunt["mates"]
        and term["r_ohm"] == book["parts"][bom["RT"]]["parameters"]["r_ohm"] == 120
        and shunt["pitch_um"] == header["pitch_um"]
        and header["post_height_um"] >= shunt["min_insertion_um"]
        and "RT.1" in nets["CANH"]
        and "JTERM.2" in nets["CANL"]
        and sorted(nets["TERM"]) == ["JTERM.1", "RT.2"],
        "CAN removable termination",
    )
    return dict(
        index_sha256=sha(index),
        versions=choices,
        packages=signed,
        bus_sha256=sha(bus),
        shunt=dict(
            mpn=term["accessory"],
            count=n,
            mates=shunt["mates"],
            nominal_ohm=term["r_ohm"],
            contact_max_ohm=shunt["contact_resistance_max_ohm"],
            qualified_a=shunt["qualified_current_a"],
            scope="Removable, no PCB or CAM land. Population, contact resistance and installed power remain open.",
        ),
    )


def origin(root, idx, src, d, review, query, mutate):
    root = Path(root)
    policy = root / "library/brief/screen.json"
    config = read(policy)
    profile = read(root / "examples/acceptance/integrated.json")
    del profile["detail"]
    spec = profile | config["ether"] | dict(ambient_c=config["ambient_c"])
    rise = min(spec["max_rise_k"], query["common"]["max_temperature_rise_c"])
    holds = []
    if not src["adc"]["raw_nominal_ok"]:
        holds.append("adc_requires_scale_factor")
    if not src["adc"]["conditional_ok"]:
        holds.append("adc_error_or_sampling")
    holds += ["power_thermal_and_emc", "independent_review_required"]
    before = [] if src["initial"]["link_ok"] else ["differential_impedance_or_timing"]
    need(
        idx["engine"] == src["mode"] == "ether_controller"
        and idx["policy_digest"] == sha(policy)
        and idx["execution"]
        == dict(op="hardware_project", brief=query["brief"], common=query["common"], books=[])
        and idx["books"] == ["ether/imports", "ether/buck"] + (["ether/isolated"] if "line_interface" in src["review"] else [])
        and idx["base_spec"] == spec
        and idx["design_spec"] == spec | dict(link_optimize=True, max_rise_k=rise)
        and spec["size_mm"] == query["brief"]["size_mm"]
        and spec["layers"] == query["brief"]["layers"]
        and spec["ambient_c"] == query["common"]["ambient_c"]
        and src["release"] is src["ok"] is src["qualified"] is src["measured"] is False
        and src["geometry_ok"] is src["routed"] is src["placed"] is src["link_ok"] is True
        and src["initial"]["holds"] == before + holds
        and idx["holds"] == src["holds"] == holds
        and idx["evidence_gaps"]
        == holds
        + [
            "stack_and_drill_process",
            "dc_drop_and_return",
            "bypass_and_plane_return",
            "link_model_and_protocol",
        ]
        and src["status"] == "review_blocked"
        and review["holds"] == d["holds"] == ["upstream"]
        and idx["power"] == review["power"] == dict(status="not_supplied")
        and idx["access"] == review["access"]
        and not review["access"]["missing"]
        and d["status"] == "structure_only"
        and d["ok"] is review["ok"] is False,
        "controller intent, limits or hold drift",
    )
    assembly = installed(root, src, d, review)
    proof = stages(src, d, idx, review, root)
    rejected = []
    if mutate:
        import surface_review

        raw = src["initial"]["solution"]
        challenged = surface_review.controls(raw["board"], raw)
        need(challenged and all(challenged.values()), "missing repair diagnostics")
        rejected.extend("surface_" + name for name in challenged)
        rejected.extend(link_controls(src, root))
        rejects(lambda: installed(root, src, d | dict(package_revisions={}), review))
        rejected.append("missing_design_revision")
        changed = deepcopy(d)
        site = next(p for p in changed["board"]["parts"] if p["mpn"] in assembly["versions"])
        site["package"] = None
        rejects(lambda: installed(root, src, changed, review))
        rejected.append("legacy_package_downgrade")
        for name, path, value in (
            ("missing_surface", ("initial","route_request","surface_repair"), False),
            ("missing_taps", ("initial","route_request","surface_taps"), False),
            ("trial_order", ("trials", 0, "mode"), "altered"),
            ("probe_allowance", ("solution", "dft", "budget"), 120001),
            ("route_policy", ("initial", "route_request", "solver"), "unknown"),
            ("stack_rc", ("initial", "audit", "geometry_drc"), False),
            ("probe_credits", ("solution", "dft", "drill_rejections"), -1),
            ("probe_witness", ("solution", "dft", "drill_pressure_audit"), {}),
            ("missing_source_revision", ("package_revisions",), {}),
            ("unrelated_shunt", ("schematic", "accessory"), "?"),
            ("extra_shunt", ("schematic", "accessory_count"), 2),
            ("source_copper", ("initial", "solution", "routes", 0, "net"), "?"),
            ("link_limit", ("link", "max_delay_ps"), 9999),
            ("selection", ("optimization", "selected", "key"), ""),
            ("lost_stack", ("initial", "stacks"), []),
            ("stale_mesh", ("refinement", "result", "link", "routes_sha256"), ""),
            ("mesh_margin", ("refinement", "check", "mesh", "margin_after_delta_ohm"), 1e6),
            ("contact_log", ("solution", "dft", "contacts"), []),
            ("missing_adc_hold", ("holds",), []),
        ):
            changed = deepcopy(src)
            row = changed
            for k in path[:-1]:
                row = row[k]
            row[path[-1]] = value
            rejects(lambda: origin(root, idx, changed, d, review, query, False))
            rejected.append(name)
    return dict(policy=sha(policy), copper=proof, assembly=assembly), rejected
