"""Conditional aggregate-current criteria for supply ordering in one exported DC graph."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path

from mcu_load_053 import (
    audit,
    legacy,
    mesh_identity,
    one,
    passive,
    require,
    verify_saved,
    wiring,
)
from mcu_supply_f0 import FLASH


def frontier(k, digital, other, passives, total_ma, reference):
    """Minimize the voltage analytically over two nonnegative current simplexes.

    The pad-wise coefficient is in µV/mA, the interval endpoints are in mA.
    All groups are disjoint. A threshold is conditional on the worst slopes
    having the indicated signs. Never replace negative margins by zero.
    """
    require(
        set(digital).isdisjoint(other)
        and set(passives).isdisjoint(set(digital) | set(other))
        and set(k) == set(digital) | set(other) | set(passives)
        and digital
        and other,
        "terminal partition",
    )
    require(
        all(isfinite(v) for v in k.values())
        and all(0 <= a <= b and isfinite(b) for a, b in passives.values())
        and total_ma > 0,
        "finite current model",
    )
    d = min(digital, key=lambda t: (k[t], t))
    a = min(other, key=lambda t: (k[t], t))
    cd, ca = k[d], k[a]
    passive_corner = {
        pin: (lo if k[pin] >= 0 else hi) for pin, (lo, hi) in passives.items()
    }
    b = sum(k[pin] * ma for pin, ma in passive_corner.items())
    ref_d, ref_other = reference
    out = dict(
        min_digital_uv_per_ma=cd,
        min_other_uv_per_ma=ca,
        digital_worst=d,
        other_worst=a,
        passive_min_uv=b,
        passive_min_vertex_ma=passive_corner,
        illustration_margin_uv=b + cd * ref_d + ca * ref_other,
        conditional_only=True,
    )
    if not (cd > 0 and ca < 0):
        return dict(out, inverse_supported=False)
    # D lower bound scales with the aggregate non-digital load U. Alternatively
    # hold D+U=T fixed. Results beyond the queried interval are left explicit.
    out.update(
        inverse_supported=True,
        other_ceiling_at_reference_digital_ma=(b + cd * ref_d) / (-ca),
        digital_floor_at_reference_other_ma=max(0.0, (-b - ca * ref_other) / cd),
        other_ceiling_at_fixed_combined_ma=(b + cd * total_ma) / (cd - ca),
    )
    return out


def direct(graph, source, higher, lower, current_ma):
    """One all-pin primal load, independently grounded at the LDO positive pad."""
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.linalg import spsolve

    pts = graph["ports"]
    n = graph["nodes"]
    start = pts[source]
    edge = np.asarray(graph["conductance_s"], dtype=float)
    i, j = edge[:, :2].astype(int).T
    g = edge[:, 2]
    gram = coo_matrix(
        (np.r_[g, g, -g, -g], (np.r_[i, j, i, j], np.r_[i, j, j, i])), shape=(n, n)
    ).tocsr()
    rhs = np.zeros(n)
    for pin, ma in current_ma.items():
        rhs[pts[pin]] -= ma / 1000.0
        rhs[start] += ma / 1000.0
    mask = np.arange(n) != start
    v = np.zeros(n)
    v[mask] = spsolve(gram[mask, :][:, mask], rhs[mask])
    residual = float(np.max(np.abs(gram @ v - rhs)))
    require(residual < 1e-8, "direct KCL")
    return float((v[pts[higher]] - v[pts[lower]]) * 1e6), residual


def analyze(d, ans, static):
    p = d["supply_audit"]
    groups = p["supply_groups"]["pairs"]
    terminals = {name: pins[0] for name, pins in groups.items()}
    vdda = terminals["VDDA"]
    digital = sorted(terminals[name] for name in ("VDD_1", "VDD_2", "VDDIO2"))
    ref = p["regulator_id"] + ".5"
    graph = ans["conductors"]["VCC"]
    feeds = sorted(set(d["schematic"]["nets"]["VCC"]) - {ref})
    require(set(graph["ports"]) == set(feeds) | {ref}, "VCC terminal coverage")
    columns = [dict(source=[ref, None], feed=feeds, returns=[])]
    pairs, rows, res = legacy.transfer(dict(conductors={"VCC": graph}), columns)
    idx = {pair: i for i, pair in enumerate(pairs)}
    base = static["output"]["VCC"]
    boot = one((x for x in p["contacts"]["legs"] if x["net"] == "BOOT0"), "BOOT0")
    intervals = {}
    for r in base["paths"]:
        pad = boot["common"] if r["id"] == boot["series"] else r["id"] + ".1"
        require(pad not in intervals and pad in feeds, "passive supply pad")
        minimum = base["preload"]["min_ma"] if r["id"] == p["preload"]["id"] else 0.0
        intervals[pad] = [minimum, r["ma"]]
    other = sorted(set(feeds) - set(digital) - set(intervals))
    require(vdda in other and p["supply_groups"]["backup"] in other, "residual current")
    bank = one(
        (x for x in p["declared_domains"] if x["name"] == "controller"), "controller"
    )
    total = bank["current_a"] * 1000
    freq = p["source"]["controller"]["stress_hclk_mhz"]
    reference = (FLASH[freq][0], FLASH[freq][1] / 1000.0)
    result = dict(
        source=ref,
        digital=digital,
        other=other,
        passives_ma=intervals,
        current_illustration_ma=dict(digital=reference[0], other=reference[1]),
        combined_illustration_ma=total,
        grid_um=ans["pitch_um"],
        refine=ans["plane_refinement"],
        residual_a=res,
        peers={},
    )
    for peer in ("VDD_1", "VDD_2"):
        lower = terminals[peer]
        diff = rows[vdda] - rows[lower]
        k = {pin: float(diff[idx[(ref, pin)]]) * 1000 for pin in feeds}
        evidence = {}
        for name, branch in (
            ("no_floor", {pin: (0.0, hi) for pin, (_, hi) in intervals.items()}),
            ("with_preload", intervals),
        ):
            obj = frontier(k, digital, other, branch, total, reference)
            vertex = {
                **obj["passive_min_vertex_ma"],
                obj["digital_worst"]: reference[0],
                obj["other_worst"]: reference[1],
            }
            voltage, kcl = direct(graph, ref, vdda, lower, vertex)
            err = abs(voltage - obj["illustration_margin_uv"])
            require(err < 1e-6, "aggregate direct solve")
            evidence[name] = dict(
                **obj, primal_uv=voltage, cross_error_uv=err, primal_residual_a=kcl
            )
        result["peers"][peer] = dict(uv_per_ma=k, **evidence)
    return result


def assess(source, load, saved):
    raw = source.read_bytes()
    d = json.loads(raw)
    audit(d, None)
    wiring(d)
    summary = json.loads(load.read_bytes())
    require(
        summary["source_sha256"] == sha256(raw).hexdigest()
        and d["key"] == summary["board"]
        and summary["qualified"] is False,
        "source identity",
    )
    static = passive(d)
    require(
        summary["static"] == static and len(saved) == len(summary["dc"]) and saved,
        "load evidence",
    )
    records = []
    for folder, entry in zip(saved, summary["dc"], strict=True):
        file = folder / "answer.json"
        data = file.read_bytes()
        request = verify_saved(d, data, file)
        q = json.loads((folder / "request.json").read_bytes())
        report = json.loads((folder / "report.json").read_bytes())
        require(
            report["source_sha256"] == summary["source_sha256"]
            and entry["matrix_sha256"] == sha256(data).hexdigest()
            and entry["request_sha256"] == request
            and entry["routes_sha256"] == report["routes_sha256"]
            and entry["exe_sha256"] == report.get("engine", report.get("exe_sha256")),
            "matrix identity",
        )
        ans = json.loads(data)
        require(
            ans["board"] == report["board"] == d["key"]
            and ans["ok"]
            and ans["copper_c"] == 75
            and q["max_drop_fraction"] == 0.015,
            "graph source",
        )
        mesh_identity(
            d,
            q,
            ans,
            report,
            (entry["grid_um"], entry["refine"], entry["contact_refine_max"]),
        )
        records.append(
            dict(matrix_sha256=entry["matrix_sha256"], **analyze(d, ans, static))
        )
        del ans, data
    return dict(
        board=d["key"],
        source_sha256=summary["source_sha256"],
        load_sha256=sha256(load.read_bytes()).hexdigest(),
        dc=records,
        actual_distribution_known=False,
        qualified=False,
        measured=False,
        operating_bound=None,
        scope="Positive pad ordering only. One fixed-temperature linear VCC copper graph per grid. Each direct "
        "downstream pad counted once. D is the sum of VDD1, VDD2 and VDDIO2. U includes VDDA, VBAT, "
        "all bypass leakage, connector loads and every remaining non-resistor current. D and U are nonnegative "
        "and may split arbitrarily. The conditional inequality is b + min(k_D)*D + min(k_U)*U >= 0. "
        "Apply BOTH inequalities. External resistor currents assume drop magnitudes up to 3.399 V, "
        "no backfeed, and 0..75 C film. The with_preload variant also requires actual preload voltage >=3.201 V. "
        "The 10 mA combined case and DS9826 bypass values are illustrative magnitudes only, not simultaneous "
        "guarantees, minima or acceptable operating limits. Unmodelled transients, package, sequencing and "
        "mesh discretization can change the sign. Original distribution counterexamples remain valid.",
    )


def main():
    p = ArgumentParser()
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--load", type=Path, required=True)
    p.add_argument("--saved", type=Path, nargs="+", required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    out = assess(args.source, args.load, args.saved)
    with args.out.open("x", encoding="utf8") as f:
        json.dump(out, f, allow_nan=False, indent=2)
    print(json.dumps(dict(qualified=False, grids=[r["grid_um"] for r in out["dc"]])))


if __name__ == "__main__":
    main()
