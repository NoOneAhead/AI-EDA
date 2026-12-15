"""Check four-layer MCU stack search evidence and exported copper without any native solves."""

import argparse
from copy import deepcopy
import cam_022
from pathlib import Path
from math import isfinite
import mcu_evidence_048 as mcu
import finish_051
from delivery_042 import (
    require,
    match,
    digest,
    verified,
    read,
    save,
    AuditError,
    partition,
)
from harness_parts_044 import near
from rmii_parts_049 import json_hash
from shapely import union_all

OLD = Path("output/v0.48.0/carrier48/package")
REQUEST = Path("examples/acceptance/mcu-package.json")


def deck_key(board):
    policy = verified(Path("library/hdi/parts23.json"))[board["process"]]
    pins = []
    for p in board["parts"]:
        pkg = p["package"]
        for number, name, role, local, group in pkg["sites"]:
            if role == "missing":
                continue
            land = deepcopy(pkg["lands"][group])
            require(
                not any(
                    land.get(k)
                    for k in (
                        "vip_um",
                        "extra_copper_um",
                        "paste_windows_um",
                        "paste_offsets",
                    )
                ),
                "SCOPE",
                "simple pads only",
            )
            if p["rot"] % 180:
                for k in ("size", "mask", "paste"):
                    land[k].reverse()
            pins.append(
                dict(
                    id=p["id"] + "." + number,
                    name=name,
                    role=role,
                    at=cam_022.trans(p, *local),
                    net=p["bind"].get(number, ""),
                    l=4 if p.get("bottom") else 1,
                    land=land,
                    array=False,
                )
            )
    return json_hash([board, policy, pins])


def check_manifest(folder):
    t = read(folder / "receipt.json")
    match(t["schema"], "ReviewPackage/1", "SCHEMA", "receipt")
    for f, h in t["entries"].items():
        file = (folder / f).resolve()
        require(
            file.is_relative_to(folder.resolve()) and file.is_file(), "ARCHIVE", "entry"
        )
        match(digest(file), h, "ARCHIVE", f)
    match(
        json_hash(
            [
                t["entries"][k]
                for k in (
                    "request.json",
                    "design.json",
                    "schematic.json",
                    "cam/manifest.json",
                )
            ]
        ),
        t["revision"],
        "REVISION",
        "package",
    )
    return t


def parent(folder):
    t = check_manifest(folder)
    match(
        t["revision"],
        "8d195f4d45d451d9ca239f82277dd25417ecb370199de8174cc88cc2bae8f155",
        "REVISION",
        "frozen carrier",
    )
    match(read(folder / "request.json"), read(REQUEST)["brief"], "INPUT", "public MCU")
    live = read(folder / "design.json")
    src = read(folder / "source.json")
    p = mcu.carrier(dict(design=src, source=src["source"]), live)
    mcu.power_matrix(src, live["key"])
    match(
        live["key"], deck_key(live["board"]), "DECK", "original board and physical pins"
    )
    match(
        live["physical"]["cases"],
        [{"conditions": a["conditions"]} for a in src["power_cases"]],
        "CORNERS",
        "original",
    )
    return (
        live,
        src,
        {
            k: p[k]
            for k in (
                "nets",
                "parts",
                "terminals",
                "nc",
                "all_top_bypass",
                "all_hse_traces",
                "all_centreline_paths",
            )
        },
    )


def stock(base, option):
    match(
        set(option), {"outer_um", "inner_um", "face_dielectric_um"}, "STOCK", "fields"
    )
    a, b, h = option["outer_um"], option["inner_um"], option["face_dielectric_um"]
    require(
        all(type(x) is int for x in (a, b, h))
        and a in (18, 35, 70)
        and b in (18, 35, 70)
        and 65 <= h <= 350,
        "STOCK",
        "material",
    )
    total = sum(base["copper"]) + sum(base["dielectric"])
    core = total - 2 * (a + b + h)
    require(300 <= core <= 1800 and total == 1600, "STOCK", "laminate")
    return dict(base, copper=[a, b, b, a], dielectric=[h, core, h])


def exposure(c, expected_ma, kind, *, corner=2, pitch=500, refine=4):
    """Rebuild pin currents and heating following physical loads, not stored power totals."""
    is_tight = corner == 2
    hot = corner > 0
    vin = 5.25 if hot else 4.75
    vbase = 3.3 * 0.985
    vmax = 3.3 * 1.015
    bound = 3.399 if is_tight else vmax
    dr = 1 - 55 * 100e-6 if is_tight else 1
    iq = 40e-6 if is_tight else 25e-6
    match(
        (
            c["pitch_um"],
            c["plane_refinement"],
            c["ambient_c"],
            c["heat_model"],
            c["max_rise_c"],
            c["h_w_m2k"],
            c["max_drop_fraction"],
        ),
        (pitch, refine, 45 if hot else 0, kind, 30, 10, 0.03),
        "BOUNDARY",
        "thermal conditions",
    )
    currents = {
        (f"U2.{hi}", f"U2.{lo}"): expected_ma / 5000
        for hi, lo in ((1, 47), (9, 8), (24, 23), (36, 35), (48, 47))
    }
    currents["J1.3", "J1.4"] = 0.08
    for r, R in ((4, 2200), (5, 2200), (6, 1800)):
        currents[f"R{r}.1", "U2.47"] = bound / (R * 0.99 * dr)
    total = sum(currents.values())
    expected = {("U1.1", "U1.2"): total + iq, **currents}
    match(len(expected), len(c["loads"]), "LOAD", "count")
    for i, ((hi, lo), load) in enumerate(zip(expected, c["loads"], strict=True)):
        match(
            (load["source"], load["sink"]),
            (["U1.5", "U1.2"] if i else ["J1.1", "J1.2"], [hi, lo]),
            "ENDPOINT",
            hi,
        )
        near(load["voltage_v"], vbase if i else vin, hi)
        near(load["amps"], expected[hi, lo], hi)
    dissipation = (vin - vbase) * total + vin * iq
    watts = {
        pin: (vmax if pin.startswith("U2.") else bound) * amps
        for (pin, _), amps in currents.items()
        if pin != "J1.3"
    }
    watts.update({f"U1.{k}": dissipation / 3 for k in (1, 2, 5)})
    match(set(watts), set(c["watts"]), "HEAT", "physical heat contacts")
    for k, w in watts.items():
        near(c["watts"][k], w, k)
    return total


def verify_solution(c, a, key, reg=None):
    match(
        (a["board"], a["converged"], a["qualified"], a["measured"]),
        (key, True, False, False),
        "SOLVE",
        "board, convergence and evidence",
    )
    for k in ("pitch_um", "plane_refinement", "heat_model", "basis"):
        match(a.get(k, "point" if k == "heat_model" else None), c[k], "BOUNDARY", k)
    near(a["max_rise_k"], a["hotspot"][2] - c["ambient_c"], "rise")
    near(a["thermal_margin_k"], c["max_rise_c"] - a["max_rise_k"], "thermal headroom")
    require(
        a["max_rise_k"] > 0
        and a["copper_w"] > 0
        and a["iterations"] > 0
        and isfinite(a["balance_w"]),
        "SCALAR",
        "field output",
    )
    total = 0
    margin = 1e9
    drop = 1e9
    match(len(c["loads"]), len(a["terminals"]), "LOAD", "post solve count")
    for i, (load, t) in enumerate(zip(c["loads"], a["terminals"], strict=True)):
        match((t["source"], t["sink"]), (load["source"], load["sink"]), "ENDPOINT", i)
        v = load["voltage_v"]
        delta = (t["feed_mv"] + t["return_mv"]) * 1e-3
        delivered = v - delta
        near(t["actual_v"], delivered, "net differential")
        depth = v * c["max_drop_fraction"] - abs(delta)
        near(t["drop_margin_mv"], depth * 1000, "rail residual")
        drop = min(drop, depth)
        if i:
            total += load["amps"]
            margin = min(margin, delivered - 3.201, 3.399 - (3.3495 - delta))
        else:
            supply = delivered
            head = supply - 3.3495 - 0.238
    match(a["ok"], drop >= 0 and a["thermal_margin_k"] >= 0, "LIMITS", "rail solve")
    passed = (
        a["ok"] and 1.45 <= supply <= 5.5 and min(head, margin) >= 0 and total <= 0.5
    )
    if reg is not None:
        for k, v in dict(
            rail_margin_v=margin, dropout_margin_v=head, load_a=total
        ).items():
            near(reg[k], v, k)
        match(reg["ok"], passed, "LIMITS", "regulator")
    return dict(
        solve_key=key,
        ok=passed,
        rise_k=a["max_rise_k"],
        rise_headroom_k=a["thermal_margin_k"],
        rail_margin_v=margin,
        dropout_margin_v=head,
        load_a=total,
        drop_margin_mv=drop * 1000,
        copper_w=a["copper_w"],
        balance_w=a["balance_w"],
        independent_field_solve=False,
    )


def projections(live, folder):
    """Parallel-plate sensitivity at unit relative permittivity, ignoring fringing."""

    def plate(n):
        marks = list(cam_022.parse_gerber(folder / "cam" / f"L{n}.gbr"))
        shape = cam_022.geometry(marks[0])
        require(not marks[0][0] and marks[0][1][0] == "R", "PLANE", "aperture")
        return shape.difference(union_all([cam_022.geometry(m) for m in marks if m[0]]))

    plane = plate(2)
    over = {"interplane": plane.intersection(plate(3)).area}
    b = live["board"]
    for name in ("OSCIN", "OSCOUT"):
        route = next(x for x in live["routes"] if x["net"] == name)
        require(
            not route["vias"] and all(line[2] == 1 for line in route["lines"]),
            "HSE",
            "top",
        )
        width = b["rules"]["width_um"].get(name, b["line"])
        shapes = [
            cam_022.geometry((False, ("C", width, width), x, y))
            for x, y, _ in route["lines"]
        ]
        for p in b["parts"]:
            pkg = p["package"]
            for number, _, _, loc, g in pkg["sites"]:
                if p["bind"].get(number) != name:
                    continue
                dims = pkg["lands"][g]["size"]
                if p["rot"] % 180:
                    dims = dims[::-1]
                shapes.append(
                    cam_022.geometry(
                        (False, ("R", *dims), cam_022.trans(p, *loc), None)
                    )
                )
        over[name] = union_all(shapes).intersection(plane).area
    return over


def sensitivity(board, over):
    w = board["line"]
    gap = board["gap"]
    foil = board["copper"]
    h = board["dielectric"]
    caps = {
        k: 8.8541878128e-6 * x / (h[1] if k == "interplane" else h[0])
        for k, x in over.items()
    }
    return dict(
        projected_pf_per_er=caps,
        outer_copper_um=foil[0],
        inner_copper_um=foil[1],
        outer_2oz_rule_margin_um=min(w, gap) - 150 if foil[0] == 70 else None,
        inner_2oz_nominal_antipad_margin_um=gap - 150 if foil[1] == 70 else None,
        nominal_symmetric_gap_after_two_etch_um=gap - 2,
        nominal_min_line_after_two_etch_um=w - 2,
        actual_impedance_verified=False,
        actual_hse_load_pf=None,
        supplier_approved=False,
    )


def changes(over, board, old, er):
    require(isfinite(er) and 1 <= er <= 20, "ASSUMPTION", "relative permittivity")
    a = sensitivity(old, over)
    b = sensitivity(board, over)
    records = {}
    for label in over:
        c0 = a["projected_pf_per_er"][label] * er
        c1 = b["projected_pf_per_er"][label] * er
        records[label] = dict(
            projected_mm2=over[label] / 1e6,
            old_pf=c0,
            candidate_pf=c1,
            delta_pf=c1 - c0,
        )
    di = records["OSCIN"]["delta_pf"]
    do = records["OSCOUT"]["delta_pf"]
    # Only apply the incremental plane difference to the old total stray assumption.
    # Unknown pre-existing contribution is never added a second time.
    delta = 1 / (1 / (16 + di) + 1 / (16 + do)) - 8
    return dict(
        **b,
        example_er=er,
        projections=records,
        series_change_pf=delta,
        old_load_assumed_pf=18,
        example_changed_load_pf=18 + delta,
        assumptions="Same actual copper shapes and assumed epsilon, pad/trace union without edge fields or mask. Add only plane delta to two 16 pF loads; 10 pF prior lumped stray remains hypothetical.",
        qualified=False,
    )


def pilots(folder, base, areas, er):
    rows = []
    for i, (outer, inner) in enumerate(((35, 35), (35, 70), (70, 70))):
        deck = stock(
            base["board"], dict(outer_um=outer, inner_um=inner, face_dielectric_um=80)
        )
        key = deck_key(deck)
        files = [
            (
                f"{n}-{inner}-80-{outer}.request.json",
                f"{n}-{inner}-80-{outer}.json",
                ma,
                kind,
                500,
                4,
            )
            for n, ma, kind in (
                (2, 10, "point"),
                (3, 36.1, "slices"),
                (4, 50, "slices"),
            )
        ]
        if i == 2:
            files.extend(
                [
                    (
                        f"check-{n}-{kind}-in.json",
                        f"check-{n}-{kind}-out.json",
                        ma,
                        kind,
                        h,
                        h // 125,
                    )
                    for n, ma, kind, h in (
                        (2, 10, "point", 250),
                        (4, 50, "point", 500),
                        (4, 50, "slices", 250),
                    )
                ]
            )
        for fname, oname, ma, kind, pitch, refine in files:
            req = read(folder / fname)
            solved = read(folder / oname)
            match(req["op"], "rail_audit", "OP", "pilot")
            match(req["board"], deck, "COPPER", "pilot")
            match(req["routes"], base["routes"], "ROUTES", "pilot")
            exposure(req["conditions"], ma, kind, pitch=pitch, refine=refine)
            summary = verify_solution(req["conditions"], solved, key)
            rows.append(
                dict(
                    source=fname,
                    request_sha=digest(folder / fname),
                    answer_sha=digest(folder / oname),
                    core_ma=ma,
                    mode=kind,
                    pitch_um=pitch,
                    plane_refinement=refine,
                    copper=deck["copper"],
                    dielectric=deck["dielectric"],
                    **summary,
                )
            )
    return dict(
        samples=rows,
        conditional_count=sum(r["ok"] for r in rows),
        last_stack=changes(areas, deck, base["board"], er),
        scope="Historical single solves. Same copper identity, retained failed point loads. No re-solve or substitution into search.",
    )


def prior_controls(folder, base):
    """Exercise port accounting and the overtemperature blocker on historical raw output."""
    q = read(folder / "check-4-point-in.json")
    a = read(folder / "check-4-point-out.json")
    key = deck_key(q["board"])
    require(
        a["ok"] is False and a["max_rise_k"] > 30,
        "CONTROL",
        "retain the failed 50 mA point case",
    )
    errors = {}

    def inject(label, raw, path, value, fn, code):
        altered = deepcopy(raw)
        item = altered
        for name in path[:-1]:
            item = item[name]
        require(item[path[-1]] != value, "UNCHANGED", label)
        item[path[-1]] = value
        try:
            fn(altered)
        except AuditError as exc:
            match(exc.code, code, "DIAGNOSTIC", label)
            errors[label] = code
            return
        raise AuditError("ACCEPTED", label)

    def boundary(t):
        exposure(t, 50, "point")

    def solve(t):
        verify_solution(q["conditions"], t, key)

    def copper(b):
        match(deck_key(b), key, "DECK", "old stress board")

    for label, path, value, code in (
        ("lost_external", ["loads", 6, "amps"], 0, "NUMBER"),
        ("wrong_drain", ["loads", 0, "sink", 1], "U2.8", "ENDPOINT"),
        ("forgotten_dissipation", ["watts", "U1.2"], 0, "NUMBER"),
        ("point_to_slices", ["heat_model"], "slices", "BOUNDARY"),
        ("relaxed_limit", ["max_rise_c"], 46, "BOUNDARY"),
    ):
        inject(label, q["conditions"], path, value, boundary, code)
    for label, path, value, code in (
        ("hot_pass", ["ok"], True, "LIMITS"),
        ("quiet_failure", ["max_rise_k"], 29, "NUMBER"),
        ("old_geometry", ["board"], base["key"], "SOLVE"),
        ("residual", ["terminals", 0, "feed_mv"], 0, "NUMBER"),
        ("missing_corner", ["converged"], False, "SOLVE"),
    ):
        inject(label, a, path, value, solve, code)
    inject("swapped_pin", q["board"], ["parts", 0, "bind", "1"], "GND", copper, "DECK")
    inject(
        "moved_mask",
        q["board"],
        ["parts", 0, "package", "lands", "1", "mask", 0],
        111,
        copper,
        "DECK",
    )
    return errors


def operating(base, req, legacy):
    match(req["package"], read(REQUEST), "INPUT", "original brief")
    match(req["op"], "stack_search", "INPUT", "operation")
    match(req["stress_core_ma"], [50], "INPUT", "frozen stress")
    point = req.get("point_stress", False)
    nominal = req.get("nominal_point", False)
    require(
        type(point) is bool and type(nominal) is bool and nominal != point,
        "INPUT",
        "point or nominal-only stress",
    )
    require(not legacy or point, "INPUT", "historical pre-cross-product run")
    return [(10, "slices"), (10, "point"), (50, "slices")] + (
        [(50, "point")] if point and not legacy else []
    )


def verify_trials(evd, req, base, legacy):
    match(evd["source"], base["key"], "ORIGINAL", "base key")
    match(evd["fixed_routes"], json_hash(base["routes"]), "ROUTES", "frozen traces")
    match((evd["qualified"], evd["measured"]), (False, False), "CLAIM", "stack")
    combos = operating(base, req, legacy)
    if not legacy:
        for field in ("nominal_point", "point_stress", "stress_core_ma"):
            match(evd[field], req.get(field, False), "INPUT", field)
    else:
        require(
            "nominal_point" not in evd and "point_stress" not in evd,
            "INPUT",
            "current search cannot use legacy interpretation",
        )
    cases = evd["conditions"]
    match(len(cases), len(combos), "COVERAGE", "stress current x heat")
    loads = []
    actual = [
        (
            round(
                sum(
                    load["amps"]
                    for load in c["loads"]
                    if load["sink"][0].startswith("U2.")
                )
                * 1000,
                9,
            ),
            c["heat_model"],
        )
        for c in cases
    ]
    match(sorted(actual), sorted(combos), "BOUNDARY", "keyed model and load coverage")
    for (ma, kind), c in zip(actual, cases, strict=True):
        loads.append(exposure(c, ma, kind))
    match(
        cases[0],
        base["physical"]["cases"][2]["conditions"],
        "BOUNDARY",
        "high sensitivity",
    )
    match(cases[1], dict(cases[0], heat_model="point"), "BOUNDARY", "nominal point")
    opts = req["choices"]
    require(1 <= len(opts) <= 8, "STOCK", "choice count")
    boards = [base["board"]] + [stock(base["board"], s) for s in opts]
    keys = [deck_key(x) for x in boards]
    match(len(set(keys)), len(keys), "STOCK", "duplicate")
    rows = evd["trials"]
    match(len(rows), len(boards), "COVERAGE", "all stocks")
    rank = []
    for index, (b, r, key) in enumerate(zip(boards, rows, keys, strict=True)):
        match(
            (r["index"], r["copper"], r["dielectric"]),
            (index, b["copper"], b["dielectric"]),
            "STOCK",
            "identity",
        )
        if "error" in r:
            require(
                r["coarse_ok"] is False and bool(r["error"]) and "checks" not in r,
                "ERROR",
                "no bypass",
            )
            continue
        match(r["key"], key, "DECK", index)
        match(r["copper_sum_um"], sum(b["copper"]), "FOIL", index)
        match(len(r["checks"]), len(cases), "COVERAGE", "trial cases")
        rises = []
        for row, load, c in zip(r["checks"], loads, cases, strict=True):
            match(
                row["case"],
                json_hash(dict(c, plane_refinement=1)),
                "COARSE_INPUT",
                "condition hash",
            )
            require(
                row["loss_w"] > 0
                and row["rise_k"] > 0
                and isfinite(row["drop_margin_mv"]),
                "SCALAR",
                index,
            )
            near(row["margin_k"], c["max_rise_c"] - row["rise_k"], "thermal margin")
            p = row["power"]
            near(p["load_a"], load, "total load")
            passed = (
                min(
                    row["drop_margin_mv"],
                    row["margin_k"],
                    p["dropout_margin_v"],
                    p["rail_margin_v"],
                )
                >= 0
                and load <= 0.5
            )
            match((row["ok"], p["ok"]), (passed, passed), "LIMITS", "trial")
            rises.append(row["rise_k"])
        near(r["peak_k"], max(rises), "trial peak")
        valid = all(o["ok"] for o in r["checks"])
        match(r["coarse_ok"], valid, "SCREEN", index)
        if valid:
            rank.append(index)
    rank.sort(key=lambda i: (sum(boards[i]["copper"]), rows[i]["peak_k"], i))
    best = [
        i
        for j, i in enumerate(rank)
        if all(rows[e]["peak_k"] > rows[i]["peak_k"] for e in rank[:j])
    ]
    match(evd["screen_frontier"], best, "FRONTIER", "non-dominated")
    order = ([0] if 0 in rank else []) + [j for j in rank if j != 0]
    winner = None
    attempted = []
    for i in order:
        if winner is not None:
            break
        attempted.append(i)
        row = rows[i]
        if "review_error" in row:
            require(row["review_error"] and "review_ok" not in row, "ERROR", i)
            continue
        match(len(row["final_rise_k"]), 2 + len(combos), "COVERAGE", "full review")
        if row["review_ok"]:
            require(
                not row["holds"] and all(0 < t <= 30 for t in row["final_rise_k"]),
                "LIMITS",
                "final",
            )
            winner = i
        else:
            require(bool(row["holds"]), "ERROR", "missing failure")
    for i, row in enumerate(rows):
        if i not in attempted:
            require(
                not {"review_ok", "review_error", "final_rise_k"}.intersection(row),
                "SKIP",
                "unranked approval",
            )
    match(evd["selected"], winner, "SELECTION", "screen candidate was not final")
    return boards, dict(
        order=order,
        frontier=best,
        final_attempts=attempted,
        selected=winner,
        keys=keys,
        declared=combos,
        coarse_order_by_foil_then_peak=rank,
        trial_terminal_data_independently_resolved=False,
    )


def board_identity(live, base, deck):
    match(live["board"], deck, "COPPER", "only stack may change")
    match(
        live["routes"],
        base["routes"],
        "ROUTES",
        "all centreline, width, annuli and probes",
    )
    for k in (
        "schematic",
        "bypass",
        "regulation",
        "fixture",
        "contacts",
        "open",
        "status",
        "measured",
        "qualified",
        "production",
    ):
        match(live[k], base[k], "INVARIANT", k)
    match(live["key"], deck_key(live["board"]), "DECK", "package")
    require(live["ok"] and not live["open"], "OPEN", "package")


def verify_cases(live, review, evd, base, legacy):
    screens = evd["conditions"]
    ordered = [
        *screens[:2],
        *sorted(screens[2:], key=lambda c: c["heat_model"] == "point"),
    ]
    expected = [x["conditions"] for x in base["physical"]["cases"][:2]] + ordered
    match(
        live["physical"]["cases"],
        [{"conditions": v} for v in expected],
        "COVERAGE",
        "unchanged input loads and boundaries",
    )
    power = review["power"]
    rows = power["cases"]
    picked = evd["trials"][evd["selected"]]
    match(
        [r["rise_k"] for r in rows],
        picked["final_rise_k"],
        "COVERAGE",
        "actual final temperatures",
    )
    match(len(rows), len(expected), "COVERAGE", "final cases")
    checks = []
    for i, (v, c) in enumerate(zip(rows, expected, strict=True)):
        match(v["index"], i, "ORDER", "case index")
        limits = v["regulation"]
        require(
            v["status"] == "screened" and 0 < v["rise_k"] <= 30 and limits["ok"],
            "LIMITS",
            "final case",
        )
        if i < 2:
            exposure(c, 10, "slices", corner=i)
        near(limits["load_a"], sum(e["amps"] for e in c["loads"][1:]), "active load")
        require(
            min(limits["rail_margin_v"], limits["dropout_margin_v"]) >= 0,
            "LIMITS",
            "rail ranges",
        )
        if "solved" not in v:
            require(legacy, "SOLVED", "missing original terminal results")
            checks.append(
                dict(terminal_verification=False, reported_rise_k=v["rise_k"])
            )
        else:
            checked = verify_solution(c, v["solved"], live["key"], limits)
            near(checked["rise_k"], v["rise_k"], "reported temperature")
            checks.append(dict(terminal_verification=True, **checked))
    require(
        live["physical"]["all_screens_met"]
        and power["ok"]
        and review["ok"]
        and not review["holds"]
        and review["artifact"]["status"] == "ready",
        "APPROVAL",
        "review",
    )
    return checks


def package(folder, selected, req, evd, ans, base, old, legacy):
    receipt = check_manifest(folder)
    match(read(folder / "stack.json"), evd, "ARCHIVE", "trial record")
    match(
        (receipt["board"], receipt["revision"], receipt["stack_index"]),
        (ans["board"], ans["revision"], ans["selected"]),
        "ARCHIVE",
        "winning stack",
    )
    match(read(folder / "source.json"), ans["design"], "ARCHIVE", "source evidence")
    request = {k: v for k, v in req.items() if k != "detail"}
    match(read(folder / "request.json"), request, "INPUT", "package request")
    match(receipt["brief_digest"], json_hash(request), "INPUT", "package hash")
    match(receipt["execution"], request, "INPUT", "operation")
    if not legacy and evd["selected"] != 0:
        gaps = {
            "clock_external_stray_not_recomputed",
            "foil_and_drill_process_limits_unverified",
            "return_and_impedance_require_new_stack_review",
        }
        for result in (ans, receipt):
            require(
                gaps.issubset(set(result["evidence_gaps"])),
                "CLAIM",
                "missing stack limitations",
            )
    live = read(folder / "design.json")
    board_identity(live, base, selected)
    match(ans["board"], live["key"], "DECK", "winner")
    board_identity(ans["design"], base, selected)
    match(ans["design"]["physical"], live["physical"], "BOUNDARY", "archive")
    review = read(folder / "review.json")
    match(review, ans["review"], "ARCHIVE", "manufacturing review")
    match(review["board"], live["key"], "DECK", "final")
    for k in ("board", "routes", "contacts", "fixture", "open", "key"):
        match(review["candidate"][k], live[k], "COPPER", k)
    screens = verify_cases(live, review, evd, base, legacy)
    source = read(old / "source.json")
    inspection = mcu.carrier(dict(source=source["source"], design=source), live)
    before, after = old / "cam", folder / "cam"
    files = {p.name for p in before.iterdir() if p.suffix in (".gbr", ".drl", ".csv")}
    match(
        {p.name for p in after.iterdir() if p.suffix in (".gbr", ".drl", ".csv")},
        files,
        "FILES",
        "artwork count",
    )
    for file in files:
        match(digest(after / file), digest(before / file), "CAM", file)
    artwork = cam_022.verify(after, live["board"], live["routes"])
    finish = finish_051.check(after, live["board"], live["routes"], True)
    match(finish["key"], live["key"], "DECK", "CAM stack")
    return dict(
        checks=screens,
        peak_k=max(a["rise_k"] for a in review["power"]["cases"]),
        compared_files=sorted(files),
        cam=artwork,
        finish=finish,
        receipt_sha256=digest(folder / "receipt.json"),
        physical=mcu.summary(
            live["schematic"]["bom"],
            partition(live["schematic"]["nets"], live["schematic"]["nc"]),
        ),
        hse_paths=inspection["clock_copper"],
        bypass=inspection["bypass"],
    )


def decision(req, ans, base, legacy):
    evd = ans["evidence"]
    boards, rank = verify_trials(evd, req, base, legacy)
    pick = rank["selected"]
    match(
        (
            ans["engine"],
            ans["original"],
            ans["trials"],
            ans["frontier"],
            ans["selected"],
            ans["ok"],
        ),
        (
            "mcu_carrier",
            base["key"],
            len(boards),
            rank["frontier"],
            pick,
            pick is not None,
        ),
        "SUMMARY",
        "ranking",
    )
    require(
        not any(ans[k] for k in ("production", "qualified", "measured")),
        "CLAIM",
        "search",
    )
    if "peak_k" in evd["trials"][0]:
        near(ans["baseline_peak_k"], evd["trials"][0]["peak_k"], "original peak")
    if pick is None:
        match(
            (ans["status"], ans["written"]),
            ("no_validated_stack", False),
            "APPROVAL",
            "failed stock",
        )
    else:
        row = evd["trials"][pick]
        match(
            ans["status"],
            "original_retained" if pick == 0 else "conditional_repair",
            "STATUS",
            "winner",
        )
        match(
            (ans["copper"], ans["dielectric"], ans["board"], ans["final_rise_k"]),
            (row["copper"], row["dielectric"], row["key"], row["final_rise_k"]),
            "SUMMARY",
            "selected fields",
        )
        near(ans["screen_peak_k"], row["peak_k"], "coarse temperature")
    return boards, rank


def mutations(req, ans, base, deck, legacy):
    rejects = {}

    def reject(label, fn, code):
        try:
            fn()
        except AuditError as error:
            match(error.code, code, "DIAGNOSTIC", label)
            rejects[label] = error.code
            return
        raise AuditError("ACCEPTED", label)

    def change(src, check, changes):
        for label, keys, value, code in changes:
            test = deepcopy(src)
            item = test
            for k in keys[:-1]:
                item = item[k]
            require(item[keys[-1]] != value, "UNCHANGED", label)
            item[keys[-1]] = value
            reject(label, lambda: check(test), code)

    first = ["evidence", "trials", 0]
    samples = first + ["checks", 0]
    point = ["evidence", "conditions", 1]
    change(
        ans,
        lambda x: decision(req, x, base, legacy),
        [
            ("changed_source", ["evidence", "source"], "0" * 64, "ORIGINAL"),
            ("route_hash", ["evidence", "fixed_routes"], "0" * 64, "ROUTES"),
            ("ranking_omission", ["evidence", "screen_frontier"], [777], "FRONTIER"),
            ("archived_winner", ["evidence", "selected"], 777, "SELECTION"),
            ("relabelled_point", point + ["heat_model"], "slices", "BOUNDARY"),
            ("ambient", point + ["ambient_c"], 25, "BOUNDARY"),
            ("wrong_h", point + ["h_w_m2k"], 20, "BOUNDARY"),
            ("wrong_endpoint", point + ["loads", 1, "sink", 1], "U2.1", "ENDPOINT"),
            ("external_zero", point + ["loads", 6, "amps"], 0, "NUMBER"),
            ("core_heat", point + ["watts", "U2.1"], 0, "NUMBER"),
            ("wrong_refinement", point + ["plane_refinement"], 1, "BOUNDARY"),
            ("copper_mass", first + ["copper_sum_um"], 0, "FOIL"),
            ("reuse_original", ["evidence", "trials", 1, "key"], base["key"], "DECK"),
            ("wrong_board_layer", first + ["dielectric", 0], 99, "STOCK"),
            ("hotter_peak", first + ["peak_k"], 999, "NUMBER"),
            ("power_loss", samples + ["loss_w"], -1, "SCALAR"),
            ("wrong_limit", samples + ["margin_k"], 99, "NUMBER"),
            ("screen_only", samples + ["case"], "f" * 64, "COARSE_INPUT"),
            ("false_certification", ["qualified"], True, "CLAIM"),
        ],
    )
    altered = deepcopy(req)
    altered["choices"].append(altered["choices"][0])
    reject("duplicate_choice", lambda: decision(altered, ans, base, legacy), "STOCK")
    if ans["ok"]:
        src = ans["design"]
        change(
            src,
            lambda x: board_identity(x, base, deck),
            [
                ("shift_part", ["board", "parts", 0, "at", 0], 111, "COPPER"),
                ("change_width", ["board", "rules", "width_um", "VCC"], 150, "COPPER"),
                ("change_plane", ["board", "planes", "2"], "VCC", "COPPER"),
                ("change_route", ["routes", 0, "lines", 0, 0, 0], 111, "ROUTES"),
                ("change_barrel", ["routes", 0, "vias", 0, "anti"], 999, "ROUTES"),
                ("bypass_waiver", ["bypass", 0, 2], 1, "INVARIANT"),
                ("altered_contact", ["contacts", 0, "margin_um"], -1, "INVARIANT"),
            ],
        )
        change(
            src,
            lambda x: verify_cases(x, ans["review"], ans["evidence"], base, legacy),
            [
                (
                    "lost_point",
                    ["physical", "cases", 3, "conditions", "heat_model"],
                    "slices",
                    "COVERAGE",
                ),
            ],
        )
        if "solved" in ans["review"]["power"]["cases"][-1]:
            change(
                ans["review"],
                lambda x: verify_cases(src, x, ans["evidence"], base, legacy),
                [
                    (
                        "unconverged",
                        ["power", "cases", -1, "solved", "converged"],
                        False,
                        "SOLVE",
                    ),
                    (
                        "wrong_terminal",
                        ["power", "cases", -1, "solved", "terminals", 2, "actual_v"],
                        0,
                        "NUMBER",
                    ),
                    (
                        "false_rise",
                        ["power", "cases", -1, "solved", "max_rise_k"],
                        0,
                        "NUMBER",
                    ),
                ],
            )
    return rejects


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--request", type=Path)
    cli.add_argument("--result", type=Path)
    cli.add_argument("--package", type=Path)
    cli.add_argument("--base", type=Path, default=OLD)
    cli.add_argument("--stress-dir", type=Path)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--er", type=float, default=4.1)
    cli.add_argument("--mutate", action="store_true")
    cli.add_argument(
        "--historical",
        action="store_true",
        help="older point_stress switched only the nominal case",
    )
    opt = cli.parse_args()
    if bool(opt.request) != bool(opt.result) or (not opt.result and not opt.stress_dir):
        cli.error("supply --request and --result, or --stress-dir")
    live, _, pins = parent(opt.base)
    areas = projections(live, opt.base)
    r = dict(
        verified_inputs=pins,
        baseline=live["key"],
        fixed_routes=json_hash(live["routes"]),
        historical=opt.historical,
        measured=False,
        production=False,
        qualified=False,
        holds=[
            "No independent field solution, measured material stack or fabrication confirmation",
            "Point and distributed heat are distinct sensitivity models, not equivalent corner coverage",
            "HSE stray, gain margin, crystal drive, VCC loading, Dk and edge timing need re-evaluation",
            "Nominal copper budget does not qualify 2 oz etch, annular ring or finished width",
            "No combined high and low load energy conservation assertion, junction limits or transient assurance",
        ],
    )
    if opt.stress_dir:
        r["pilots"] = pilots(opt.stress_dir, live, areas, opt.er)
        if opt.mutate:
            r["pilot_rejections"] = prior_controls(opt.stress_dir, live)
    if opt.result:
        ans = read(opt.result)
        req = read(opt.request)
        r["hashes"] = dict(result=digest(opt.result), request=digest(opt.request))
        if "evidence" not in ans:
            require(
                opt.package is not None
                and ans.get("written") is True
                and ans.get("ok") is True,
                "ARCHIVE",
                "need detail or complete package",
            )
            require(
                not {"design", "review"}.intersection(ans),
                "ARCHIVE",
                "partial detailed result",
            )
            ans = dict(
                ans,
                evidence=read(opt.package / "stack.json"),
                design=read(opt.package / "source.json"),
                review=read(opt.package / "review.json"),
            )
            r["evidence_from"] = "packaged trial file"
        else:
            r["evidence_from"] = "detailed reply"
        boards, rank = decision(req, ans, live, opt.historical)
        r["decision"] = rank
        r["physical_sensitivity"] = [
            changes(areas, b, live["board"], opt.er) for b in boards
        ]
        pick = rank["selected"]
        if pick is not None:
            if not opt.package:
                cli.error("selected board requires --package")
            r["package"] = package(
                opt.package,
                boards[pick],
                req,
                ans["evidence"],
                ans,
                live,
                opt.base,
                opt.historical,
            )
        elif opt.package:
            cli.error("failed search cannot have a winning package")
        if opt.mutate:
            r["rejections"] = mutations(
                req,
                ans,
                live,
                boards[pick] if pick is not None else None,
                opt.historical,
            )
    save(opt.out, r)
    print(
        "MATCH",
        pins,
        "selection",
        r.get("decision", {}).get("selected"),
        len(r.get("rejections", {})),
        "stack injections rejected",
        len(r.get("pilot_rejections", {})),
        "pilot injections rejected",
        "unverified physical boundaries",
    )


if __name__ == "__main__":
    main()
