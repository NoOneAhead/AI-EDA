"""Three uniform native pressure snapshots. No mesh, outer loop or model certificate.

Caller independently verifies the native engine, run identities and admissible
assembly, then commits the input digest. Rehashing untrusted pairs alone cannot
establish their origin. Only the final linear RHS of each grid is compared.
"""

from copy import deepcopy
from fractions import Fraction as F

from strap_dc_060 import digest, need
from thermal_bound_060 import binary, downward, operator, residual, upward
from hashlib import sha256
import json

TAG = " | request-sha256="


def inputs(doc, pairs):
    """Compute only from already authenticated q,v inputs, never trust a self-declared digest."""
    need(len(pairs) == 3, "three thermal snapshots")
    order = sorted(pairs, key=lambda p: p[0]["conditions"]["pitch_um"])
    return digest([[digest(q), digest(v)] for q, v in order])


def pressure(q, allow_untagged):
    c = q["conditions"]
    basis = c["basis"]
    need(
        isinstance(basis, str) and basis.strip() and basis.count(TAG) <= 1,
        "thermal basis",
    )
    tagged = TAG in basis
    if tagged:
        base = basis.split(TAG)[0]
        raw = dict(q, conditions=dict(c, basis=base))
        # thermal_corner_053.bind uses ASCII escapes even for Chinese text.
        payload = json.dumps(
            raw, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
        need(
            base.strip() and basis == base + TAG + sha256(payload).hexdigest(),
            "stale request tag",
        )
    else:
        need(allow_untagged is True, "untagged thermal request")
        raw = q
    same = {k: v for k, v in raw["conditions"].items() if k != "pitch_um"}
    return tagged, digest(same)


def linear(q, v):
    """For the exact links underlying one native slices snapshot."""
    c = q["conditions"]
    pitch = c["pitch_um"]
    need(
        c["heat_model"] == v["heat_model"] == "slices" and not q["board"].get("npth"),
        "unsupported sheet",
    )
    op = operator(q["board"], q["routes"], pitch, c["h_w_m2k"])
    t = v["thermal"]
    err = binary(t["residual_inf"])
    need(
        t["nodes"] == op["nodes"]
        and t["nonzero"] == op["nz"]
        and 0 <= err <= F.from_float(1e-10),
        "terminal thermal system",
    )
    flux, eps = residual(op, err, binary(v["max_rise_k"]))
    return dict(
        reported_w=t["residual_inf"],
        flux_upper_w=upward(flux),
        inverse_upper_k_w=upward(op["uniform"]),
        last_linear_error_upper_k=upward(eps),
        updated_rhs_fixed=True,
        mesh_error_upper_k=None,
        outer_error_upper_k=None,
    )


def row(doc, q, v):
    c = q["conditions"]
    p = c["pitch_um"]
    need(
        set(q) == {"op", "board", "routes", "conditions", "detail"}
        and q["op"] == "rail_audit"
        and q["detail"] is True
        and q["board"] == doc["board"]
        and q["routes"] == doc["routes"]
        and v["board"] == doc["key"],
        "assembly or operator",
    )
    keys = {
        "heat_model",
        "basis",
        "pitch_um",
        "ambient_c",
        "h_w_m2k",
        "loads",
        "watts",
        "max_rise_c",
        "max_drop_fraction",
        "plane_refinement",
    }
    need(
        keys <= set(c) <= keys | {"damping", "max_iterations"}
        and c["heat_model"] == "slices"
        and c["watts"]
        and len(c["watts"]) <= 2048
        and all(0 <= binary(w) <= 100 for w in c["watts"].values())
        and 1 <= len(c["loads"]) <= 64
        and all(
            0 < binary(t["amps"]) <= 10 and 0.01 <= binary(t["voltage_v"]) <= 100
            for t in c["loads"]
        )
        and 0 < binary(c["max_drop_fraction"]) < 1
        and -50 <= binary(c["ambient_c"]) <= 120
        and 0 < binary(c["max_rise_c"])
        and type(p) is int
        and p == v["pitch_um"]
        and type(c["plane_refinement"]) is int
        and c["plane_refinement"] == v.get("plane_refinement", 1) in (1, 2, 4, 5, 8)
        and p % c["plane_refinement"] == 0
        and p // c["plane_refinement"] >= 40,
        "uniform pressure definition",
    )
    need(
        v["basis"] == c["basis"]
        and v["converged"] is True
        and v["mesh_qualified"] is False
        and v["measured"] is False
        and v["qualified"] is False
        and not {"feedback", "refined"} & v.keys(),
        "unverified thermal reply",
    )
    # Reuse the frozen pressure checker for terminal orientation, copper
    # power, regulator-domain floor, margin, status and heat balance.
    from check_mcu_export_053 import check_answer

    check_answer(q, v, doc["key"])
    y = binary(v["max_rise_k"])
    (x, z), level, tmp = v["hotspot"]
    need(
        all(type(t) is int and t % p == p // 2 for t in (x, z))
        and abs(binary(tmp) - y - binary(c["ambient_c"])) < F(1, 10**9)
        and abs(binary(v["thermal_margin_k"]) + y - binary(c["max_rise_c"]))
        < F(1, 10**9),
        "hot cell or limit",
    )
    history = v["iteration_log"]
    need(
        2 <= len(history) == v["iterations"] <= c.get("max_iterations", 15) <= 40
        and all(r["i"] == i for i, r in enumerate(history, 1)),
        "thermal history",
    )
    last = history[-1]
    need(
        0 <= binary(last["change_k"]) < F.from_float(0.01)
        and 0 <= binary(last["change_a"]) < F.from_float(1e-6)
        and last["rise_k"] == v["max_rise_k"]
        and last["heat_error_w"] == v["balance_w"]
        and last["iterations"] == v["thermal"]["iterations"]
        and last["copper_w"] == v["copper_w"]
        and binary(v["copper_w"]) >= 0
        and last["warm"] is v["thermal"]["warm"] is True,
        "terminal thermal solve",
    )
    error = linear(q, v)
    cap = binary(c["max_rise_c"])
    eps = binary(error["last_linear_error_upper_k"])
    return dict(
        query=digest(q),
        response=digest(v),
        pitch_um=p,
        native_ok=v["ok"],
        rise_k=v["max_rise_k"],
        hotspot=[x, z, level],
        linear=error,
        frozen_rise_k=[downward(max(F(), y - eps)), upward(y + eps)],
        margin_k=downward(cap - y),
        frozen_margin_k=downward(cap - y - eps),
    )


def spread(doc, pairs, *, expected, allow_untagged=False):
    need(inputs(doc, pairs) == expected, "trusted thermal snapshot digest")
    flavors = {pressure(q, allow_untagged) for q, _ in pairs}
    need(len(flavors) == 1, "inconsistent pressure or tags")
    tagged, key = flavors.pop()
    rows = sorted([row(doc, q, v) for q, v in pairs], key=lambda r: r["pitch_um"])
    need(len({t["pitch_um"] for t in rows}) == 3, "distinct uniform thermal grids")
    # Smallest possible separation of the three peaks under their respective
    # outward linear error intervals. If intervals overlap, no positive floor
    # is asserted. This is not an upper error bound for any one grid.
    peak = [binary(r["rise_k"]) for r in rows]
    gap = max(binary(r["frozen_rise_k"][0]) for r in rows) - min(
        binary(r["frozen_rise_k"][1]) for r in rows
    )
    floor = max(F(), gap)
    out = dict(
        schema="PressureGridSpread/1",
        inputs=expected,
        board=doc["key"],
        routes=digest(doc["routes"]),
        request_tags=tagged,
        pressure=key,
        rows=rows,
        all_native_ok=all(r["native_ok"] for r in rows),
        observed_spread_k=upward(max(peak) - min(peak)),
        min_frozen_rhs_separation_k=downward(floor),
        min_worst_error_to_any_common_scalar_k=downward(floor / 2),
        least_observed_margin_k=min(r["margin_k"] for r in rows),
        least_frozen_margin_k=min(r["frozen_margin_k"] for r in rows),
        mesh_upper_k=None,
        outer_iteration_upper_k=None,
        model_upper_k=None,
        qualified=False,
        adopted=False,
        measured=False,
        scope="Three converged controller pressure snapshots at their own final fixed RHS. At least one exact linear peak differs from any common scalar by at least half the separation. Includes changes in deposited Joule heat. No bound for one named pitch, coupled convergence, operating power or physical temperature.",
    )
    out["status"] = "UNKNOWN" if out["all_native_ok"] else "SCREEN_EXCEEDED"
    return out


def controls(doc, pairs, *, expected, allow_untagged=False):
    """Check both untrusted mutations and structural checks with a rehashed bundle."""
    opts = dict(allow_untagged=allow_untagged)
    rows = list(pairs)
    original = digest([doc, rows])
    origin = spread(doc, rows, expected=expected, **opts)
    rejected = []

    def reject(label, patch, *, wrong=False):
        sample = deepcopy(rows)
        q, v = sample[0]
        patch(q, v, sample)
        token = "!" if wrong else inputs(doc, sample)
        try:
            spread(doc, sample, expected=token, **opts)
        except (ValueError, KeyError):
            rejected.append(label)
        else:
            raise ValueError("thermal mutation accepted " + label)

    reject("digest", lambda q, v, s: None, wrong=True)
    reject("reused_mesh", lambda q, v, s: s.__setitem__(0, s[1]))
    reject("reused_answer", lambda q, v, s: s.__setitem__(0, (q, s[1][1])))
    reject("feedback", lambda q, v, s: q.update(feedback=[]))
    reject("frozen_geometry", lambda q, v, s: q["routes"].reverse())
    reject(
        "convection",
        lambda q, v, s: q["conditions"].update(
            h_w_m2k=q["conditions"]["h_w_m2k"] + 0.1
        ),
    )
    reject("power", lambda q, v, s: q["conditions"]["watts"].clear())
    reject(
        "false_tag",
        lambda q, v, s: q["conditions"].update(basis="other" + TAG + "0" * 64),
    )
    reject("mismatched_echo", lambda q, v, s: v.update(basis=v["basis"] + "?"))
    reject(
        "operator",
        lambda q, v, s: v["thermal"].update(nonzero=v["thermal"]["nonzero"] + 2),
    )
    reject("residual", lambda q, v, s: v["thermal"].update(residual_inf=1.01e-10))
    reject(
        "negative_residual", lambda q, v, s: v["thermal"].update(residual_inf=-1e-12)
    )
    reject("bool_residual", lambda q, v, s: v["thermal"].update(residual_inf=True))
    reject(
        "detached_peak",
        lambda q, v, s: v["iteration_log"][-1].update(rise_k=v["max_rise_k"] + 1),
    )
    reject(
        "premature_exit", lambda q, v, s: v["iteration_log"][-1].update(change_k=0.01)
    )
    reject("contact", lambda q, v, s: v.update(refined={}))
    reject("qualification", lambda q, v, s: v.update(mesh_qualified=True))
    need(
        digest([doc, rows]) == original and origin["status"] != "PASS",
        "mutated pressure evidence",
    )
    return rejected
