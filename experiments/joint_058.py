"""Independent DC transfer bounds on existing extracted graphs, with no prescribed MCU current."""

from hashlib import sha256
from math import isfinite, isclose
from pathlib import Path
import json

import numpy as np
from scipy.sparse import csr_matrix, diags
from scipy.sparse.linalg import splu
from scipy.sparse.csgraph import dijkstra

BOOK = Path(__file__).with_name("regulator_058.json")
REVIEW = "62a3fe4414e230d0444b9be78494222a23432b54036a25415b29fa4c27267101"
YES, NO, UNKNOWN = "MATCH", "MISMATCH", "UNKNOWN"


def need(c, why):
    if not c:
        raise ValueError("E_JOINT " + why)


def pairs(seq):
    z = dict(seq)
    need(len(seq) == len(z), "duplicate key")
    return z


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=pairs)


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def digest(v):
    return sha256(
        json.dumps(
            v,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def profile(path=BOOK):
    need(
        sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == REVIEW,
        "unreviewed specification",
    )
    return read(path)


def band(actual, limits, opened=False, outer=False):
    """Outer numerical enclosures can confirm containment, not certify an excursion."""
    if actual is None or None in actual:
        return UNKNOWN
    a, b = actual
    lo, hi = limits
    need(
        all(isfinite(i) for i in [a, b, lo, hi]) and a <= b and lo <= hi, "bad interval"
    )
    fits = (lo < a and b < hi) if opened else (lo <= a and b <= hi)
    if fits:
        return YES
    return UNKNOWN if outer and not (a > hi or b < lo) else NO


def point_evidence(points, actual):
    """Point data covers only the very same condition. Typical values do not qualify."""
    if any(r is None or None in r or r[0] != r[1] for r in actual.values()):
        return None
    return next(
        (
            r["max_ua"]
            for r in points
            if "max_ua" in r
            and set(r) - {"max_ua", "typ_ua"} == set(actual)
            and all(r[k] == v[0] for k, v in actual.items())
        ),
        None,
    )


class Paths:
    """An actual path resistance bounds driving resistance and all passive pair transfers."""

    def __init__(self, graph, terminals):
        self.ids = graph["ports"]
        n = graph["nodes"]
        need(
            n > 0
            and len(self.ids) == len(terminals)
            and set(self.ids) == set(terminals)
            and all(type(i) is int and 0 <= i < n for i in self.ids.values()),
            "conductor ports",
        )
        t = np.asarray(graph["conductance_s"], dtype=float)
        need(
            t.shape == (graph["edges"], 3) and len(t) > 0 and np.isfinite(t).all(),
            "invalid graph",
        )
        i, j = t[:, 0].astype(int), t[:, 1].astype(int)
        need(
            (i == t[:, 0]).all()
            and (j == t[:, 1]).all()
            and (i != j).all()
            and min(i.min(), j.min()) >= 0
            and max(i.max(), j.max()) < n
            and (t[:, 2] > 0).all(),
            "invalid resistance",
        )
        x = csr_matrix((t[:, 2], (i, j)), shape=(n, n))
        x = x + x.T  # combine parallel branches in siemens before inversion
        self.responses = {}
        self.residual = {}
        need(
            np.isfinite(dijkstra(x, directed=True, indices=0)).all(),
            "disconnected graph",
        )
        # Each unit excitation is balanced by port zero. R_ab follows by superposition.
        # Compute KCL from individual physical branches, not the assembled sparse matrix.
        lap = (diags(np.asarray(x.sum(axis=1)).ravel()) - x).tocsc()
        lu = splu(lap[1:, 1:])
        for p, source in self.ids.items():
            rhs = np.zeros(n)
            rhs[source] += 1.0
            rhs[0] -= 1.0
            volts = np.zeros(n)
            volts[1:] = lu.solve(rhs[1:])
            current = t[:, 2] * (volts[i] - volts[j])
            delta = (
                np.bincount(i, current, minlength=n)
                - np.bincount(j, current, minlength=n)
                - rhs
            )
            self.residual[p] = float(np.sum(np.abs(delta)))
            need(self.residual[p] < 1e-6, "KCL bound")
            self.responses[p] = {q: float(volts[node]) for q, node in self.ids.items()}
        x.data = 1.0 / x.data
        self.x = x
        self.cache = {}

    def span(self, start, dest):
        need(bool(start) and bool(dest), "missing endpoint")
        high = 0
        path_high = 0
        max_residual = 0
        witness = None
        for p in start:
            if p not in self.cache:
                dist = dijkstra(self.x, directed=True, indices=self.ids[p])
                need(np.isfinite(dist).all(), "disconnected graph")
                self.cache[p] = {q: float(dist[node]) for q, node in self.ids.items()}
            for q in dest:
                path = self.cache[p][q]
                path_high = max(path_high, path)
                z = self.responses
                nominal = (z[p][p] - z[p][q]) - (z[q][p] - z[q][q])
                # The error voltage arises from driving residual currents. A full
                # L1 norm overbounds the positive part; use a small floating guard.
                err = self.residual[p] + self.residual[q]
                max_residual = max(err, max_residual)
                v = nominal + (err + 1e-8) * path
                need(-1e-13 <= v <= path * (1 + 2e-5) + 1e-13, "passivity bound")
                v = max(0, min(path, v))
                if witness is None or v > high:
                    high, witness = v, [p, q]
        return {
            "ohm": high,
            "pair": witness,
            "series_ceiling_ohm": path_high,
            "worst_residual_l1_a": max_residual,
        }


def local(deck, sc, nets, reg, row, ctl, upstream, rail, ground):
    pins = {k: [reg + "." + p for p in a] for k, a in row["pins"].items()}
    for key, net in [
        ("input", upstream),
        ("enable", upstream),
        ("output", rail),
        ("ground", ground),
        ("open", None),
    ]:
        for p in pins[key]:
            need(
                ([k for k, a in nets.items() if p in a] == ([net] if net else []))
                and (p in sc["nc"]) == (net is None),
                "regulator topology",
            )
            need(deck[reg]["bind"].get(p.split(".")[1]) == net, "physical net mismatch")
    for kind, n in (("cin", upstream), ("cout", rail)):
        c = ctl[kind]
        need(
            c + ".1" in nets[n]
            and c + ".2" in nets[ground]
            and deck[c]["bind"] == {"1": n, "2": ground},
            "capacitor polarity",
        )
    return pins


def terms(rail, ctx, gr):
    p = ctx["pins"]
    gnd = gr[ctx["ground"]]
    vin = gr[ctx["input"]]
    pos = gr[rail]
    pre = ctx["resistor"]
    return {
        "cin": vin.span([ctx["connector"][0]], [ctx["cin"] + ".1"]),
        "cin_return": gnd.span([ctx["connector"][1]], [ctx["cin"] + ".2"]),
        "feed": vin.span([ctx["connector"][0]], p["input"]),
        "enable": vin.span([ctx["connector"][0]], p["enable"]),
        "input_return": gnd.span([ctx["connector"][1]], p["ground"]),
        "positive": pos.span(p["output"], sorted(pos.ids)),
        "return": gnd.span(p["ground"], sorted(gnd.ids)),
        "preload_positive": pos.span(p["output"], [pre + ".1"]),
        "preload_return": gnd.span(p["ground"], [pre + ".2"]),
    }


def cap_checks(caps, row):
    out = []
    for k, c in enumerate(caps):
        tc = c["temperature_change"]
        base = None if tc is None else c["uf"] * (1 - c["tolerance"]) * (1 - tc)
        req = row["cout_effective_uf"][0] if k else row["cin_recommended_effective_uf"]
        out.append(
            dict(
                nominal_uf=c["uf"],
                before_bias_uf=base,
                required_uf=req,
                retention_needed=None if req is None or base is None else req / base,
                actual_effective_uf=None,
            )
        )
    return out


def evaluate(ctx, path, row, caps, group_ma, book):
    # L is a quantified test range. No lower bound assumption on MCU/IO DC draw.
    L = row["load_ma"][1]
    r = {k: v["ohm"] for k, v in path.items()}
    ci = ctx["connector_v"]
    target = ctx["goal_v"]
    vo = row["output_v"]
    checks = {}
    budget = {}
    windows = {}

    def evaluate_port(tag, base, limits, local_r, common_r, opened=False):
        # B denotes the total additional current in mA across BOTH rails.
        fixed = (L * local_r + group_ma * common_r) / 1000
        extent = [base[0] - fixed, base[1] + fixed]
        windows[tag] = extent
        checks[tag] = band(extent, limits, opened, outer=True)
        margin = min(base[0] - limits[0], limits[1] - base[1]) - fixed
        budget[tag] = {
            "common_millivolts_per_extra_ma": common_r,
            "margin_mv": 1000 * margin,
            "extra_ma_ceiling": None if common_r == 0 else 1000 * margin / common_r,
        }

    evaluate_port(
        "input", ci, row["vin_v"], 0, r["feed"] + r["input_return"], row["open"]
    )
    evaluate_port(
        "enable",
        ci,
        [row["enable_high_v"], row["vin_v"][1]],
        0,
        r["enable"] + r["input_return"],
    )
    evaluate_port(
        "input_capacitor", ci, [0, caps[0]["rated_v"]], 0, r["cin"] + r["cin_return"]
    )
    evaluate_port("output", vo, target, r["positive"], r["return"])
    evaluate_port("preload", vo, target, r["preload_positive"], r["preload_return"])
    # At the regulated lower boundary, the physical preload alone must draw enough.
    R = book["preloads"][ctx["resistor_mpn"]]
    tc = max(abs(T - 20) for T in ctx["film_c"]) * R["tcr_per_k"]
    rhi = R["ohm"] * (1 + R["tol"]) * (1 + tc)
    rlo = R["ohm"] * (1 - R["tol"]) * (1 - tc)
    knee = rhi * row["load_ma"][0] / 1000
    wr = windows["preload"]
    imin = 1000 * wr[0] / rhi
    checks["preload_at_regulated_boundary"] = (
        YES if imin > row["load_ma"][0] else UNKNOWN
    )
    checks["connector_projection"] = band(ci, row["vin_v"], row["open"])
    checks["nominal_input_cap_recommendation"] = (
        YES if caps[0]["uf"] >= row["cin_suggested_nominal_uf"] else NO
    )
    checks["nominal_cap_voltages"] = (
        YES
        if checks["input_capacitor"] == YES
        and windows["output"][1] <= caps[1]["rated_v"]
        else UNKNOWN
    )
    if row["header_en_v"] is not None:
        checks["table_enable"] = band(
            windows["enable"], [row["header_en_v"]] * 2, outer=True
        )
    if row["header_local_uf"] is not None:
        checks["table_local_cap_nominals"] = (
            YES if [c["uf"] for c in caps] == row["header_local_uf"] else NO
        )
    checks["steady_source_accuracy_if_all_conditions_hold"] = band(vo, target)
    checks["pressure_only_load_projection"] = band(
        [ctx["pressure_ma"]] * 2, row["load_ma"], row["open"]
    )
    auxiliary = point_evidence(
        row["ground_current"], dict(vin_v=windows["input"], load_ma=ctx["load_ma"])
    )
    if row["startup"] is not None:
        s = row["startup"]
        checks["startup_test_inputs"] = band(
            windows["input"], [s["vin_v"]] * 2, outer=True
        )
        checks["startup_test_endpoint_in_output_spec"] = band(
            [s["to_pct"] * 3.3 / 100] * 2, target
        )
    checks["working_load"] = band(ctx["load_ma"], row["load_ma"], row["open"])
    dependencies = [
        "injection_or_backdrive",
        "junction_temperature",
        "steady_foldback",
        "actual_enable_current",
        "effective_input_bypass_and_source_impedance",
        "effective_output_capacitance",
        "output_esr",
        "external_capacitance",
        "startup_and_ramp",
        "continuous_rating",
        "electrothermal_envelope",
        "copper_and_numerical_error",
        "working_input_pin_voltage",
        "working_load_voltage",
    ]
    checks["loaded_ground_current"] = YES if auxiliary is not None else UNKNOWN
    # The frozen archives contain no reviewed values for these operating conditions.
    # Expose missing inputs instead of implicitly treating absent limits as zero.
    checks.update({k: UNKNOWN for k in dependencies if k not in checks})
    # An interval containing both accepted and rejected values is inconclusive.
    first = min(
        (v["extra_ma_ceiling"], k)
        for k, v in budget.items()
        if v["extra_ma_ceiling"] is not None
    )
    heat_load_only = (windows["input"][1] - vo[0]) * L
    return dict(
        input_source=ctx["connector"],
        part=ctx["part"],
        reg=ctx["reg"],
        preload=ctx["resistor"],
        output_cap=ctx["cap_mpn"][1],
        checks=checks,
        paths=path,
        windows_zero_aux_v=windows,
        margin=budget,
        conditional_group_load_ma=group_ma,
        conditional_local_max_ma=L,
        conditional_additional_group_ma_strictly_below=max(0, first[0])
        if first[0] > 0
        else None,
        limiting=first[1],
        preload_max_ohm=rhi,
        threshold_voltage_at_min_load_v=knee,
        preload_at_regulated_boundary_ma=[imin, 1000 * wr[1] / rlo],
        conditional_pressure_ma=ctx["pressure_ma"],
        ground_working_upper_ua=auxiliary,
        load_term_full_range_endpoint_mw=heat_load_only,
        ground_term_mw=None,
        cap_screen=cap_checks(caps, row),
        source_window_v=vo,
        working_load_upper_ma=ctx["load_ma"][1],
        all_conditions_established=all(c == YES for c in checks.values()),
    )


def contexts(src, sc, board, book, alt):
    a = src["supply_audit"]
    nets = sc["nets"]
    ground = board["ground"]
    deck = {v["id"]: v for v in board["parts"]}
    need(
        len(deck) == len(board["parts"])
        and {k: v["mpn"] for k, v in deck.items()} == sc["bom"],
        "BOM",
    )
    ratings = a["accuracy"]["rails"]
    out = {}
    for rail, entry in ratings.items():
        required = entry["required"]
        reg = required["id"]
        part = sc["bom"][reg]
        row = book["regulators"][part]
        incident = [
            d for d in a["domains"] if any(p.startswith(reg + ".") for p in d["feed"])
        ]
        need(len(incident) == 1, "one upstream source")
        inp = incident[0]
        up = inp["net"]
        sense = inp["source"]
        need(sense[0] in nets[up] and sense[1] in nets[ground], "source terminals")
        controls = {}
        for c in a["capacitors"]["bypass"]:
            if c["supply"].startswith(reg + "."):
                net = deck[c["id"]]["bind"]["1"]
                k = "cin" if net == up else "cout"
                need(k not in controls and net in (rail, up), "local assignments")
                controls[k] = c["id"]
        pins = local(deck, sc, nets, reg, row, controls, up, rail, ground)
        if alt:
            ba = alt["power_banks"][rail]
            need(
                ba["ports"] == pins
                and ba["id"] == reg
                and ba["mpn"] == part
                and ba["source_v"] == row["output_v"]
                and all(ba[k] == v for k, v in controls.items()),
                "candidate bindings",
            )
            upper = ba["operating_max_ma"]
        else:
            need(
                all(
                    isclose(v, w)
                    for v, w in zip(a["source_v"], row["output_v"], strict=True)
                ),
                "source rating",
            )
            upper = required["load_ma"][1]
        need(upper is None, "new operating envelope requires separate evidence review")
        loads = [z for z in a["domains"] if z["net"] == rail]
        # The replacement changes the regulator and local capacitors only.
        pulls = [
            k
            for k, v in sc["bom"].items()
            if v in book["preloads"]
            and k + ".1" in nets[rail]
            and k + ".2" in nets[ground]
        ]
        need(
            len(pulls) == 1 and deck[pulls[0]]["bind"] == {"1": rail, "2": ground},
            "physical preload",
        )
        need(
            any(
                z["feed"] == [pulls[0] + ".1"] and z["returns"] == [pulls[0] + ".2"]
                for z in loads
            ),
            "preload domain",
        )
        out[rail] = dict(
            part=part,
            reg=reg,
            pins=pins,
            input=up,
            ground=ground,
            connector=sense,
            resistor=pulls[0],
            resistor_mpn=sc["bom"][pulls[0]],
            cin=controls["cin"],
            cap_mpn=[sc["bom"][controls[k]] for k in ("cin", "cout")],
            connector_v=a["input_connector_v"],
            goal_v=a["output_spec_v"],
            film_c=required["ambient_to_film_c"],
            load_ma=[None, upper],
            pressure_ma=1000 * sum(z["current_a"] for z in loads),
        )
    need(
        len({(c["input"], c["ground"], *c["connector"]) for c in out.values()}) == 1,
        "shared input",
    )
    return out


def graph_review(src, alt, case, board, routes, request, answer, pitch, book):
    sc = (alt or src)["schematic"]
    need(
        request["board"] == board
        and request["routes"] == routes
        and request["pitch_um"] == pitch == answer["pitch_um"]
        and request["plane_refinement"] == 4 == answer["plane_refinement"]
        and request["matrices"] is True
        and answer["board"] == case
        and answer["ok"] is True
        and request["copper_c"] == 75 == answer["copper_c"],
        "extraction mismatch",
    )
    ctx = contexts(src, sc, board, book, alt)
    gr = {k: Paths(g, sc["nets"][k]) for k, g in answer["conductors"].items()}
    total = sum(book["regulators"][c["part"]]["load_ma"][1] for c in ctx.values())
    rails = {}
    for rail, c in ctx.items():
        row = book["regulators"][c["part"]]
        caps = [book["local_caps"][k] for k in c["cap_mpn"]]
        rails[rail] = evaluate(c, terms(rail, c, gr), row, caps, total, book)
    return rails
