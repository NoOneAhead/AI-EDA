"""Mutants on a signed corner; no native rerun."""

from copy import deepcopy
from pathlib import Path
import bank_heat_057 as heat
from thermal_gate_055 import read


def controls(pkg, trials, folder):
    s, t, book = heat.inputs(pkg, trials)
    a, b = t["alternatives"][0], t["layout"][0]
    cases = list(heat.requests(s, a, b, book, heat.DEFAULT))
    m, z = cases[0]
    ans = read(folder / "case-0" / "answer.json")
    reference = heat.validate(s, a, book, m, z, ans)
    reasons = {}

    def reject(name, call, expect):
        try:
            call()
        except (ValueError, AssertionError, RuntimeError) as e:
            heat.need(expect in str(e), "bad diagnosis " + repr(e))
            reasons[name] = str(e)
            return
        raise AssertionError(name + " was accepted")

    def mutate(name, keys, new, expect):
        v = deepcopy(ans)
        x = v
        for k in keys[:-1]:
            x = x[k]
        x[keys[-1]] = new
        reject(name, lambda: heat.validate(s, a, book, m, z, v), expect)

    mutate(
        "same_board_wrong_corner",
        ["basis"],
        cases[1][1]["conditions"]["basis"],
        "request binding",
    )
    mutate("reroute", ["board"], "0" * 64, "request binding")
    mutate("mesh_claim", ["mesh_qualified"], True, "promotion")
    mutate("hardware_claim", ["measured"], True, "promotion")
    mutate("status_override", ["ok"], not ans["ok"], "native decision")
    mutate("fake_convergence", ["iteration_log", -1, "change_k"], 1, "native decision")
    mutate("cross_case_watts", ["copper_w"], ans["copper_w"] * 1.25, "Joule balance")
    mutate(
        "negative_sheet",
        ["conductors", 0, "joule_w", "sheet"],
        -0.1,
        "conductor residual",
    )
    mutate("kcl", ["conductors", 0, "kcl_a"], 0.1, "conductor residual")
    mutate("invalid_load", ["terminals", -1, "source"], ["x", "y"], "load contacts")
    mutate("missing_return", ["terminals", 0, "return_mv"], 999, "ground rise")
    mutate("fake_load_rail", ["terminals", 0, "actual_v"], 0, "actual voltage")
    mutate("drop_allowance", ["terminals", 0, "drop_margin_mv"], 0, "drop budget")
    mutate("clipped_peak", ["max_rise_k"], 0, "final rise")
    mutate("off_board", ["hotspot", 0], [-1, -1], "hotspot bounds")
    mutate("energy", ["iteration_log", 0, "heat_error_w"], 1e-2, "thermal iterations")
    for key, val in [
        ("h", heat.DEFAULT["h"] + 1),
        ("projection", "groups"),
        ("plane", 2),
        ("bias_ua", 4000),
    ]:
        cm, cz = next(heat.requests(s, a, b, book, dict(heat.DEFAULT, **{key: val})))
        reject(
            "different_" + key,
            lambda: heat.validate(s, a, book, cm, cz, ans),
            "request binding",
        )
    bad = deepcopy(b)
    bad["repair"]["access"]["routes"][0]["lines"].pop()
    reject(
        "stale_route",
        lambda: next(heat.requests(s, a, bad, book, heat.DEFAULT)),
        "final route digest",
    )
    reject(
        "missing_endpoint", lambda: heat.summary([reference] * 16), "contact coverage"
    )
    s1 = deepcopy(s)
    for rows in (s1["physical"]["cases"], s1["supply_audit"]["cases"]):
        sample = next(e for e in rows if e["id"] == heat.DEFAULT["case"])
        sample["conditions"]["loads"][-1]["amps"] *= 2
    reject(
        "repeated_sink",
        lambda: next(heat.requests(s1, a, b, book, heat.DEFAULT)),
        "rail total",
    )
    for label in [r["id"] for r in s["physical"]["cases"]] + ["domain_pressure"]:
        rows = list(heat.requests(s, a, b, book, dict(heat.DEFAULT, case=label)))
        heat.need(
            len(rows) == 16
            and len({heat.identity(m["contacts"]) for m, _ in rows}) == 16,
            "source corners",
        )
        heat.need(
            len({q["conditions"]["basis"] for _, q in rows}) == 16,
            "distinct signatures",
        )
    # Preserve the legacy 23 checks. These challenges alter all scalar copies
    # of a peak together, rather than relying on the final-rise equality.
    legacy = reasons
    reasons = {}
    mutate("production_claim", ["production"], True, "promotion")
    mutate("solver_level", ["level"], 1, "iteration domain")
    mutate("negative_dt", ["iteration_log", -1, "change_k"], -0.01, "iteration deltas")
    mutate("negative_di", ["iteration_log", -1, "change_a"], -1e-7, "iteration deltas")
    mutate("first_warm", ["iteration_log", 0, "warm"], True, "iteration deltas")
    mutate("negative_loss", ["iteration_log", 0, "copper_w"], -1.0, "iteration deltas")
    mutate("matrix_residual", ["thermal", "residual_inf"], 1.1e-10, "thermal matrix")
    mutate("matrix_initial", ["thermal", "initial_inf"], -1.0, "thermal matrix")
    mutate("matrix_nodes", ["thermal", "nodes"], 0, "thermal matrix")
    mutate("matrix_nonzero", ["thermal", "nonzero"], 0, "thermal matrix")
    mutate("matrix_iterations", ["thermal", "iterations"], 4001, "thermal matrix")
    mutate("matrix_warm", ["thermal", "warm"], False, "thermal matrix")
    mutate("layer_type", ["hotspot", 1], True, "hotspot bounds")
    cond = z["conditions"]
    stop = deepcopy(ans)
    stop["iteration_log"] = stop["iteration_log"][:1]
    first = stop["iteration_log"][0]
    stop.update(iterations=1, status="not_converged", converged=False, ok=False)
    for src_key, dst in (
        ("rise_k", "max_rise_k"),
        ("copper_w", "copper_w"),
        ("heat_error_w", "balance_w"),
    ):
        first[src_key] = stop[dst]
    first["change_k"] = stop["max_rise_k"]
    reject(
        "false_iteration_limit",
        lambda: heat.validate(s, a, book, m, z, stop),
        "invalid stopping step",
    )

    def replace_peak(value, all_steps=False):
        v = deepcopy(ans)
        ok = value <= cond["max_rise_c"] and reference["drop_budget_mv"] >= 0
        v.update(
            max_rise_k=value,
            thermal_margin_k=cond["max_rise_c"] - value,
            ok=ok,
            status="screened" if ok else "limit_exceeded",
        )
        v["hotspot"][2] = cond["ambient_c"] + value
        if all_steps:
            for step in v["iteration_log"][:-1]:
                step["rise_k"] += value - ans["max_rise_k"]
        v["iteration_log"][-1]["rise_k"] = value
        return heat.validate(s, a, book, m, z, v)

    reject("coherent_zero", lambda: replace_peak(0.0), "peak below area mean")
    reject("coherent_negative", lambda: replace_peak(-1.0), "peak below area mean")
    width, height = z["board"]["size"]
    mean = (sum(cond["watts"].values()) + ans["copper_w"]) / (
        2e-12 * width * height * cond["h_w_m2k"]
    )
    # A plausible clipped peak above the area mean should still contradict
    # the observed final changes even if all summary fields agree.
    clipped = (mean + min(ans["max_rise_k"], cond["max_rise_c"])) / 2
    if clipped <= mean or abs(clipped - ans["max_rise_k"]) < 1.0:
        clipped = ans["max_rise_k"] + 1.0
    reject(
        "coherent_clipping",
        lambda: replace_peak(clipped),
        "peak inconsistent with damping",
    )
    reject(
        "coherent_shift",
        lambda: replace_peak(clipped, all_steps=True),
        "cold peak inconsistent",
    )
    return dict(
        controls=legacy,
        thermal_controls=reasons,
        baseline=reference["status"],
        profiles=8,
        combinations=128,
    )


if __name__ == "__main__":
    import sys
    import json

    print(json.dumps(controls(*(Path(x) for x in sys.argv[1:])), indent=2))
