"""Independent RC rank and nominal AC checks. No native calls or grade changes."""

import math
from itertools import product

from analog_parts_035 import values
from delivery_042 import require, match, unique


def check_filter(source, spec, book, common):
    """Call after the existing BOM, topology and input checks in capture_conditions."""
    data = source["electrical"]["filter"]
    pool, parts = book["interfaces"]["filter"], book["parts"]
    amp = book["interfaces"]["buffer"]["mpn"]
    gbw = parts[amp]["parameters"]["gbw_typ_hz"]
    fp, fs = spec["pass_hz"], spec["stop_hz"]
    t0, t1 = spec["ambient_c"]
    temps = (t0, t1 + common["max_temperature_rise_c"])
    source_r = spec["source_ohm"]

    def near(actual, expected, field):
        require(
            type(actual) in (float, int)
            and math.isfinite(actual)
            and math.isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-18),
            "RC",
            field,
        )

    def options(field, nominal, key):
        items = unique((opt["mpn"], opt) for opt in pool[field])
        for name, opt in items.items():
            p = parts[name]["parameters"]
            for a, b in [
                (nominal, key),
                ("tolerance_pct",) * 2,
                ("tcr_ppm_per_k",) * 2,
            ]:
                near(opt[a], p[b], name)
            require(
                p[key] > 0 and (key != "c_f" or p["dielectric"] == "C0G"), "RC", name
            )
        return items

    def loss(f, tau, buffer):
        gain = 1 / (1 + 1j * math.tau * f * tau)
        if buffer:
            gain /= 1 + 1j * f / gbw
        return -20 * math.log10(abs(gain))

    rs = options("resistors", "ohm", "r_ohm")
    cs = options("capacitors", "farad", "c_f")
    rows = data["evaluated"]
    require(len(rows) == len(rs) * len(cs) > 0, "RC", "coverage")
    scores = []
    for row, (r, c) in zip(rows, product(rs, cs), strict=True):
        match((row["resistor"], row["capacitor"]), (r, c), "RC", "pair order")
        rr, cf = rs[r]["ohm"], cs[c]["farad"]
        near(row["ohm"], rr, r)
        near(row["farad"], cf, c)
        corners = [
            (source_r + x) * y
            for t in temps
            for x in values(parts[r], "r_ohm", t)
            for y in values(parts[c], "c_f", t)
        ]
        tau = min(corners), (source_r + rr) * cf, max(corners)
        require(tau[0] > 0 and len(row["tau_s"]) == 3, "RC", "time constants")
        for actual, expected in zip(row["tau_s"], tau, strict=True):
            near(actual, expected, "tau")
        low, high = loss(fp, tau[2], True), loss(fs, tau[0], False)
        score = min(spec["max_loss_db"] - low, high - spec["min_stop_db"])
        for key, value in (
            ("pass_loss_db", low),
            ("stop_loss_db", high),
            ("margin_db", score),
        ):
            require(abs(row[key] - value) <= 1e-10, "RC", key)
        require(row["feasible"] is (score >= 0), "RC", "feasibility")
        scores.append(score)

    best = max(range(len(rows)), key=scores.__getitem__)
    require(
        type(data["chosen_index"]) is int
        and data["chosen_index"] == best
        and scores[best] >= 0,
        "RC",
        "winner",
    )
    selected = rows[best]
    match(source["filter"], selected, "RC", "summary")
    match(data["selected"], selected, "RC", "winner")
    match(
        data["eir"]["parts"],
        [
            ["V", "V", "IN", "0", 0, {"ac": 1}],
            ["RS", "R", "IN", "SRC", source_r],
            ["RF", "R", "SRC", "F", selected["ohm"]],
            ["CF", "C", "F", "0", selected["farad"]],
            ["BUF", "E", "B", "0", 1, {"cp": "F", "cn": "0"}],
            ["POLE_R", "R", "B", "ADC", 1],
            ["POLE_C", "C", "ADC", "0", 1 / (math.tau * gbw)],
        ],
        "RC",
        "linear follower EIR",
    )
    peak = 0.0
    require(len(data["nominal_ac"]) == 2, "RC", "AC coverage")
    for sample, hz in zip(data["nominal_ac"], (fp, fs), strict=True):
        near(sample["hz"], hz, "frequency")
        expected = loss(hz, selected["tau_s"][1], True)
        delta = sample["loss_db"] - expected
        require(
            abs(delta) < 1e-7 and abs(sample["error_db"] - delta) < 1e-10, "RC", "AC"
        )
        peak = max(peak, abs(delta))
    return dict(
        pairs=len(rows),
        feasible=sum(x >= 0 for x in scores),
        chosen_index=best,
        worst_margin_db=scores[best],
        ac_delta_db=peak,
        corners_per_pair=len(corners),
    )


def rc_controls(source, spec, book, common):
    from copy import deepcopy
    from delivery_042 import AuditError

    failures = {}
    for label, change in (
        ("omitted_pair", lambda f: f["evaluated"].pop()),
        ("wrong_index", lambda f: f.update(chosen_index=-1)),
        ("bad_margin", lambda f: f["evaluated"][0].update(margin_db=1.0)),
        ("tau", lambda f: f["evaluated"][0]["tau_s"].__setitem__(2, 0.0)),
        ("stale_eir_cap", lambda f: f["eir"]["parts"][3].__setitem__(4, 0.0)),
        ("detached_eir", lambda f: f["eir"]["parts"][2].__setitem__(3, "SRC")),
        ("false_ac", lambda f: f["nominal_ac"][0].update(loss_db=0.0)),
        ("forged_residual", lambda f: f["nominal_ac"][1].update(error_db=0.1)),
        ("wrong_frequency", lambda f: f["nominal_ac"][0].update(hz=0.0)),
    ):
        edited = deepcopy(source["electrical"]["filter"])
        change(edited)
        try:
            check_filter(
                {"electrical": {"filter": edited}, "filter": source["filter"]},
                spec,
                book,
                common,
            )
        except AuditError as e:
            if e.code != "RC":
                raise
            failures[label] = e.location
        else:
            raise AssertionError(label)
    return failures
