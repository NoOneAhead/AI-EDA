"""Independent M05 review of one delivered package, without executing a solver.

Thermal mesh consistency, finite-volume comparison bound and operating demand
are distinct. The model is the steady, two-face cooled native sheet model.
A cold start in contract_053 independently binds the input, run and application.
"""

import argparse
import json
from math import fsum, isclose, isfinite, pi, sin
from pathlib import Path

from common_024 import sha
from check_mcu_export_053 import check_answer
from mcu_declared_053 import declared
import thermal_corner_053 as corner

GRIDS = (
    (500, "slices"),
    (500, "point"),
    (250, "slices"),
    (200, "slices"),
    (250, "point"),
    (200, "point"),
    (250, "slices"),
)
SENSITIVITY = ((200, 7, 1), (200, 7, 2), (200, 8, 1), (200, 9, 1))


def need(test, reason):
    if not test:
        raise ValueError("M05 " + reason)


def number(v):
    need(type(v) in (int, float) and isfinite(v), "finite number")
    return v


def read(path):
    def strict(pairs):
        result = dict(pairs)
        need(len(pairs) == len(result), "duplicate JSON field")
        return result

    data = json.loads(path.read_bytes(), object_pairs_hook=strict)
    json.dumps(data, allow_nan=False)
    return data


def compare(a, b):
    return isclose(number(a), number(b), abs_tol=1e-6, rel_tol=1e-10)


def sample(board, key, c, reply, *, subcell=None):
    pitch = c["pitch_um"]
    h = number(c["h_w_m2k"])
    size = board["size"]
    n = len(board["copper"])
    need(
        type(pitch) is int
        and 100 <= pitch <= 1500
        and 0.1 <= h <= 500
        and -50 <= number(c["ambient_c"]) <= 120
        and len(size) == 2
        and n >= 2
        and all(type(x) is int and x >= 2 * pitch and x % pitch == 0 for x in size)
        and size[0] * size[1] * n // pitch**2 <= 300000
        and 0 < number(c["max_drop_fraction"]) < 1
        and 0 < number(c["max_rise_c"])
        and 1 <= len(c["loads"]) <= 64
        and all(
            0 < number(t["amps"]) <= 10 and 0.01 <= number(t["voltage_v"]) <= 100
            for t in c["loads"]
        )
        and (
            c.get("heat_model", "point") in ("point", "land", "slices")
            if subcell is None
            else c["heat_model"] == "refined"
        )
        and c.get("plane_refinement", 1) in (1, 2, 4, 5, 8)
        and pitch % c.get("plane_refinement", 1) == 0
        and pitch // c.get("plane_refinement", 1) >= 40
        and 0.1 <= number(c.get("damping", 0.8)) <= 1,
        "native domain",
    )
    k = reply["iterations"]
    limit = c.get("max_iterations", 15)
    need(
        type(k) is type(limit) is int
        and 2 <= k <= limit <= 40
        and reply["level"] == 3
        and reply["converged"] is True
        and reply.get("production", False)
        is reply["qualified"]
        is reply["measured"]
        is False
        and reply.get("mesh_qualified", False) is False
        and number(reply["max_rise_k"]) >= 0
        and number(reply["copper_w"]) >= 0
        and abs(number(reply["balance_w"])) < 1e-7,
        "solver identity, convergence or energy",
    )
    pt, layer, temp = reply["hotspot"]
    need(
        type(layer) is int
        and 1 <= layer <= n
        and len(pt) == 2
        and all(
            type(x) is int
            and 0 <= x < edge
            and (
                x % pitch == pitch // 2
                if subcell is None
                else 0 <= subcell[i] < subcell[i + 2] <= edge
                and x == (subcell[i] + subcell[i + 2]) // 2
            )
            for i, (x, edge) in enumerate(zip(pt, size, strict=True))
        )
        and number(temp) <= 200,
        "hotspot not a cell centre",
    )
    need(
        c["watts"] and all(0 <= number(v) <= 100 for v in c["watts"].values()),
        "source power",
    )
    checked = check_answer({"board": board, "conditions": c}, reply, key)
    # The only thermal sinks are two equally cooled board faces. Their
    # area-weighted rise cannot exceed the peak. Deduct the entire residual.
    total = fsum(c["watts"].values()) + reply["copper_w"]
    sink = 2 * h * size[0] * size[1] * 1e-12
    floor = (total - abs(reply["balance_w"])) / sink
    rise = reply["max_rise_k"]
    need(rise + 1e-9 >= floor, "peak below area mean from energy balance")
    return dict(
        rise_k=rise,
        margin_k=number(c["max_rise_c"]) - rise,
        rail_min_mv=min(number(t["drop_margin_mv"]) for t in reply["terminals"]),
        balance_w=reply["balance_w"],
        hotspot=checked["hotspot"],
        mean_floor_k=floor,
        pitch_um=pitch,
        h_w_m2k=h,
        model=c.get("heat_model", "point"),
        refine=c.get("plane_refinement", 1),
        total_w=total,
    )


def rail_margin(supply, conditions, answer, claimed):
    """Fixed current high-source translation, independent of the logged scalar."""
    lo, hi = map(number, supply["output_spec_v"])
    low, high = map(number, supply["source_v"])
    need(0 < lo <= low <= high <= hi, "rail envelope")
    outputs = []
    for load, terminal in zip(conditions["loads"], answer["terminals"], strict=True):
        if load["source"] == conditions["loads"][0]["source"]:
            continue
        v = number(terminal["actual_v"])
        need(
            load["source"] == terminal["source"]
            and load["sink"] == terminal["sink"]
            and number(load["voltage_v"]) == low,
            "wrong regulator domain",
        )
        outputs.append(min(v - lo, hi - (high + v - low)))
    need(
        outputs
        and min(outputs) >= 0
        and number(claimed) >= 0
        and abs(min(outputs) - claimed) <= 1e-8,
        "thermal trial rail margin",
    )
    return min(outputs)


def comparison_k_w(board, pitch, h):
    """Source-independent Green-function upper bound for a discrete sheet.

    Remove all copper enhancement and vias in the quadratic form. The
    remaining SPD matrix has larger inverse diagonal (Rayleigh). Every
    transfer coefficient is bounded by the largest inverse diagonal by
    Cauchy-Schwarz. The separable sheet has cosine modes on insulated edges.
    In each nonconstant mode (lambda I + Z)^-1 <= I/lambda. The constant
    mode has two parallel paths to ambient through the stack.
    """
    nx, ny = [n // pitch for n in board["size"]]
    need(
        min(nx, ny) >= 2
        and len(board["dielectric"]) + 1 == len(board["copper"])
        and all(number(d) > 0 for d in board["dielectric"])
        and number(h) > 0,
        "passive stack",
    )
    depth = [0.0]
    for d in board["dielectric"]:
        depth.append(depth[-1] + d * 1e-6 / 0.3)
    z_max = max(
        (1 / h + d) * (1 / h + depth[-1] - d) / (2 / h + depth[-1]) for d in depth
    )
    constant = z_max / (pitch * 1e-6) ** 2

    def modes(n):
        return [
            (4 * 0.3 * 100e-6 * sin(pi * k / (2 * n)) ** 2, 2 if k else 1)
            for k in range(n)
        ]

    x, y = modes(nx), modes(ny)
    total = fsum(wx * wy / (a + b) for a, wx in x for b, wy in y if a + b > 0)
    # Round outward beyond summation and transcendental arithmetic noise.
    return (constant + total) * (1 + 1e-10) / (nx * ny)


def operating(board, demand, vin, grids):
    need(len(vin) == 2 and 0 < number(vin[0]) <= number(vin[1]), "input bounds")
    missing = []
    if demand is None:
        missing.append("unavailable operating ledger")
        upper = None
    else:
        rails = demand["rails"]
        need(
            rails and "VIN" in rails and set(rails) >= {"VCC", "VEXT"},
            "domain coverage",
        )
        for name, row in rails.items():
            missing.extend(name + "/" + pin for pin in row["missing"])
            if row["upper_ma"] is None and not row["missing"]:
                missing.append(name + "/upper_ma")
        if demand["rated_for_operation"] is not True:
            missing.append("rated operating current per rail")
        upper = demand["input_upper_ma"]
        need(upper == rails["VIN"]["upper_ma"], "input ledger")
        if upper is None or demand["output_upper_ma"] is None:
            missing.append("input and output current bounds")
        else:
            need(
                number(upper) >= number(demand["output_upper_ma"]) > 0,
                "passive regulator supply",
            )
    h = min(r["h_w_m2k"] for r in grids)
    bound = max(
        comparison_k_w(board, pitch, h)
        for pitch in sorted({r["pitch_um"] for r in grids})
    )
    # Every positive injection is supplied by VIN. Charge all input energy,
    # including energy exported to off-board loads, to a worst-case PCB cell.
    watts = None if missing else upper * vin[1] / 1000
    return dict(
        missing=sorted(missing),
        supply_upper_ma=upper,
        max_supply_v=vin[1],
        power_upper_w=watts,
        worst_h_w_m2k=h,
        arbitrary_injection_k_w=bound,
        upper_k=None if watts is None else bound * watts,
    )


def decision(declared_rows, grid, weak, exports, work):
    need(
        declared_rows
        and len(grid) == len(GRIDS)
        and len(weak) == len(exports) == len(SENSITIVITY),
        "response count",
    )
    need(
        all((r["pitch_um"], r["model"]) == g for r, g in zip(grid, GRIDS, strict=True))
        and grid[6]["h_w_m2k"] == 7
        and all(r["h_w_m2k"] == grid[0]["h_w_m2k"] for r in grid[:6])
        and all(r["refine"] == 1 for r in grid)
        and all(
            (r["pitch_um"], r["h_w_m2k"], r["refine"]) == s and r["model"] == "slices"
            for rows in (weak, exports)
            for r, s in zip(rows, SENSITIVITY, strict=True)
        ),
        "grid order or boundary",
    )
    groups = dict(
        declared=declared_rows,
        original=grid[:4],
        extra=grid[4:],
        exposure=weak,
        conditional=exports,
    )
    margins = {
        k: min(number(r["margin_k"]) for r in rows) for k, rows in groups.items()
    }
    blockers = [k for k, v in margins.items() if v < 0]
    hard = any(margins[k] < 0 for k in ("declared", "original"))
    rows = declared_rows + grid + weak + exports
    need(all(number(r["rise_k"]) >= 0 for r in rows), "negative rise")
    cap = rows[0]["rise_k"] + rows[0]["margin_k"]
    need(
        cap > 0 and all(compare(r["rise_k"] + r["margin_k"], cap) for r in rows),
        "changed limit",
    )

    # Resolution, source stencil and plane perturbations are empirical
    # differences. No Richardson estimate is inferred for dissimilar grids.
    def delta(a, b):
        return abs(a["rise_k"] - b["rise_k"])

    differences = dict(
        coarse_slices=delta(grid[0], grid[2]),
        fine_slices=delta(grid[2], grid[3]),
        coarse_point=delta(grid[1], grid[4]),
        fine_point=delta(grid[4], grid[5]),
        source=delta(grid[3], grid[5]),
        weak=delta(grid[6], weak[0]),
        plane=delta(weak[0], weak[1]),
        conditional_plane=delta(exports[0], exports[1]),
    )
    issues = []
    for name in ("slices", "point"):
        if differences["fine_" + name] > differences["coarse_" + name]:
            issues.append(name + " spread not decreasing")
    for data in (weak, exports):
        if (
            data[0]["rise_k"] < data[2]["rise_k"]
            or data[2]["rise_k"] < data[3]["rise_k"]
        ):
            issues.append("inconsistent response to stronger cooling")
    allowance = (
        max(differences[k] for k in ("fine_slices", "fine_point", "weak"))
        + differences["source"]
        + max(differences["plane"], differences["conditional_plane"])
        + 0.01
    )
    residual = min(margins.values()) - allowance
    if residual < 0:
        issues.append("insufficient observed margin after sensitivity allowance")
    if any(r["rail_min_mv"] < 0 for r in rows):
        issues.append("outside electrical conditions")
    w = work["upper_k"]
    if w is None or work["missing"]:
        issues.append("incomplete operating bound")
    elif number(w) < 0 or w + allowance > cap:
        issues.append("conservative power bound inconclusive")
    return dict(
        status="FAIL" if hard else "UNKNOWN" if blockers or issues else "PASS",
        minima_k=margins,
        exceeded=blockers,
        issues=issues,
        empirical_deltas_k=differences,
        sensitivity_allowance_k=allowance,
        adjusted_observed_margin_k=residual,
        operating=work,
    )


def selection(trial, key, routes, *, ledger):
    """A rejected reinforcement can only fall back to its witnessed input."""
    need(
        trial["ok"] is True and trial["key"] == key and trial["route_sha256"] == routes,
        "selected copper identity",
    )
    step = trial["ordered_ports"]
    first = step["before_sha256"]
    if step.get("thermal_ok") is True:
        j = step["selected"]
        need(type(j) is int and 0 <= j < len(step["attempts"]), "ordered supply choice")
        first = step["attempts"][j]["route_sha256"]
    if "reinforcement" not in trial:
        need(not ledger and first == routes, "unrecorded reinforcement")
        return "legacy"
    branch = trial["reinforcement"]
    need(branch["before_sha256"] == first, "different baseline route")
    if branch["accepted"] is True:
        return "reinforced"
    need(
        branch["accepted"] is False and first == routes and branch.get("rejected"),
        "unwitnessed reversal to baseline",
    )
    return "retained_baseline"


def verify(pkg, heat_dir, exposure_dir, engine):
    from contract_053 import digest, one_trial, thermal

    pkg, heat_dir, exposure_dir = map(Path, (pkg, heat_dir, exposure_dir))
    receipt = sha(pkg / "receipt.json")
    idx = read(pkg / "receipt.json")
    for f in ("design.json", "source.json", "request.json"):
        need(sha(pkg / f) == idx["entries"][f], "receipt " + f)
    src = read(pkg / "source.json")
    d = read(pkg / "design.json")
    b = src["board"]
    key = src["key"]
    routes = digest(src["routes"])
    cases = src["physical"]["cases"]
    rules = idx["execution"]["common"]
    need(
        key == idx["board"] == d["key"]
        and d["board"] == b
        and src["routes"] == d["routes"]
        and d["schematic"] == src["schematic"]
        and d["physical"]["cases"] == [dict(conditions=x["conditions"]) for x in cases]
        and sorted({t["conditions"]["ambient_c"] for t in cases}) == rules["ambient_c"]
        and src["source"]["ambient_c"] == rules["ambient_c"]
        and src["source"]["max_rise_c"] == rules["max_temperature_rise_c"]
        and idx["execution"]["brief"] == read(pkg / "request.json"),
        "one package, ambient endpoints and frozen design",
    )
    prechecked = declared(src, idx)
    declared_rows = [
        sample(b, key, x["conditions"], r["solved"])
        for x, r in zip(cases, idx["power"]["cases"], strict=True)
    ]
    trial = one_trial(idx, routes)
    stress = max(cases, key=lambda x: sum(x["conditions"]["watts"].values()))
    need(stress["id"] == trial["stress"], "highest declared injection")
    basis = stress["conditions"]
    heat = read(heat_dir / "summary.json")
    thermal(heat_dir, heat, idx, src, trial, engine, routes)
    grid = []
    verified_rails = []
    for i, (pitch, model) in enumerate(GRIDS):
        c = dict(
            basis,
            heat_model=model,
            pitch_um=pitch,
            plane_refinement=1,
            h_w_m2k=7 if i == 6 else basis["h_w_m2k"],
        )
        q = corner.bind(
            dict(op="rail_audit", board=b, routes=src["routes"], conditions=c)
        )
        ans = read(heat_dir / f"{i}.json")
        if i < 4:
            m = trial["assess"][i]
            need(
                m["ok"] is True
                and ans["ok"] is True
                and m["status"] == ans["status"]
                and abs(number(m["balance_w"])) < 1e-7
                and number(m["margin_v"]) >= 0,
                "trial not accepted",
            )
            verified_rails.append(
                rail_margin(src["supply_audit"], q["conditions"], ans, m["margin_v"])
            )
        grid.append(sample(b, key, q["conditions"], ans))
    exposure = read(exposure_dir / "summary.json")
    conditional = read(exposure_dir / "export.json")
    need(
        corner.SCENARIOS == SENSITIVITY
        and exposure == corner.audit(pkg, exposure_dir, engine)
        and conditional
        == json.loads(
            json.dumps(
                corner.compare_export(pkg, exposure_dir, engine), allow_nan=False
            )
        ),
        "exposure or conditional drift",
    )
    weak, exports = [], []
    for i in range(len(SENSITIVITY)):
        for leaf, group in (("", weak), ("export", exports)):
            loc = exposure_dir / str(i) / leaf
            q = read(loc / "request.json")
            reply = read(loc / "answer.json")
            group.append(sample(b, key, q["conditions"], reply))
    need(
        sorted({r["h_w_m2k"] for r in declared_rows}) == [basis["h_w_m2k"]]
        and basis["h_w_m2k"] >= 7,
        "uncovered exposure",
    )
    mode = selection(trial, key, routes, ledger="demand" in src["supply_audit"])
    if mode == "reinforced":
        from reinforcement_054 import chain, surface_evidence

        extra = chain(trial, routes, key)
        surface_evidence(src, extra)
        final = extra["thermal"][-1]
        first = weak[0]
        need(
            extra["accepted"] is True
            and extra["balance"]["board"] == key
            and extra["stress"]
            == dict(
                basis, pitch_um=200, heat_model="slices", plane_refinement=1, h_w_m2k=7
            )
            and final["ok"] is True
            and final["route_sha256"] == routes
            and final["hotspot"][:2] == first["hotspot"][:2]
            and compare(final["hotspot"][2], first["hotspot"][2])
            and compare(final["rise_k"], first["rise_k"])
            and compare(final["thermal_margin_k"], first["margin_k"])
            and number(final["rail_margin_v"]) >= 0
            and abs(number(final["balance_w"])) < 1e-7,
            "final thermal lineage",
        )
        verified_rails.append(
            rail_margin(
                src["supply_audit"],
                extra["stress"],
                read(exposure_dir / "0/answer.json"),
                final["rail_margin_v"],
            )
        )
    ledger = None
    if "demand" in src["supply_audit"]:
        from mcu_demand_054 import verify as checked_demand

        ledger = checked_demand(src)
    work = operating(
        b,
        ledger,
        src["supply_audit"]["input_connector_v"],
        declared_rows + grid + weak + exports,
    )
    result = decision(declared_rows, grid, weak, exports, work)
    if "accuracy" in src["supply_audit"]:
        from thermal_projection_055 import survey

        folder = heat_dir.parent / "projections"
        side = survey(pkg, folder, engine)
        need(
            side == read(folder / "survey.json")
            and side["routes_sha256"] == routes
            and side["revision"] == idx["revision"],
            "unbound thermal projection",
        )
        result["projection"] = {
            "sha256": sha(folder / "survey.json"),
            "failed": side["failed"],
            "changes": side["changes"],
        }
        if side["failed"]:
            result["issues"].append("additional thermal projection exceeded a limit")
            if result["status"] == "PASS":
                result["status"] = "UNKNOWN"
    omitted = {}
    for row in cases:
        pins = {
            p: w - basis["watts"].get(p, 0)
            for p, w in row["conditions"]["watts"].items()
            if w > basis["watts"].get(p, 0)
        }
        if pins:
            omitted[row["id"]] = pins
    need(
        sha(pkg / "receipt.json") == receipt
        and prechecked["m05_negative"] == (result["minima_k"]["declared"] < 0),
        "revision drift",
    )
    return dict(
        result,
        schema="ThermalGate/1",
        board=key,
        revision=idx["revision"],
        routes_sha256=routes,
        receipt_sha256=receipt,
        engine=engine,
        method_sha256=sha(__file__),
        files={
            str(f.parent.name + "/" + f.name): sha(f)
            for f in (
                heat_dir / "summary.json",
                exposure_dir / "summary.json",
                exposure_dir / "export.json",
            )
        },
        declared_count=len(cases),
        grid_count=len(grid),
        exposure_count=len(weak),
        conditional_count=len(exports),
        stress=stress["id"],
        verified_output_margins_v=verified_rails,
        selection=mode,
        watts_above_peak_case_by_pin=omitted,
        largest_balance_error_w=max(
            abs(r["balance_w"]) for r in declared_rows + grid + weak + exports
        ),
        scope="Passive DC demand without backdrive, board cell rise under the declared two-face sheet model. The mesh allowance is empirical and does not establish continuum convergence. No junction, contact, guaranteed convection, dynamics, production or measurement.",
        production=None,
        measured=False,
        certification=None,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    args = cli.parse_args()
    root = args.root
    engine = read(root / "cold/cold.json")["engine"]
    result = verify(
        root / "cold/initial/package", root / "heat", root / "exposure", engine
    )
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
