"""Derive conditional fabrication limits without treating a planning guide as a supplier guarantee."""

import argparse
import json
import math
from pathlib import Path

from mcu_origin_053 import packet, provenance, check, window

SOURCES = {
    "position_and_copper": "https://aptpcb.com/en/capabilities/rigid-pcb",
    "bore": "https://aptpcb.com/en/blog/dimensional-inspection-guide",
    "ring_and_mechanical_drill": "https://aptpcb.com/en/blog/annular-ring-rules-and-drill-tolerance-for-pcb",
    "header_reference": "https://suddendocs.samtec.com/prints/tsw-xxx-xx-xxx-x-xx-xxx-mkt.pdf",
    "header_pcb": "https://suddendocs.samtec.com/prints/tsw-d.pdf",
}
# Supplier planning guides do not commit to these combined tolerances. Position
# is stated relative to a datum, not relative to copper. A CAM contract would
# additionally have to bind the hole/land relative shift and residual etch loss.
STANDARD = dict(
    position_axis_um=50, tool_over_um=75, bore_error_um=76, pad_loss_per_edge_um=0
)
TIGHT = dict(
    position_axis_um=30, tool_over_um=50, bore_error_um=76, pad_loss_per_edge_um=0
)
LEGACY = dict(
    position_axis_um=50, tool_over_um=75, bore_error_um=75, pad_loss_per_edge_um=0
)


def envelope(rows, minimum, ring, high, aspect, **scenario):
    check(
        set(scenario) == set(STANDARD)
        and all(
            type(v) in (int, float) and math.isfinite(v) and v >= 0
            for v in scenario.values()
        ),
        "E_TOLERANCE",
    )
    check(len(rows) > 0 and min(minimum, ring, high, aspect) > 0, "E_MODEL")
    radial = math.sqrt(2) * scenario["position_axis_um"]
    tool_plus = scenario["tool_over_um"]
    finished_error = scenario["bore_error_um"]
    erosion = scenario["pad_loss_per_edge_um"]
    via = []
    pins = []
    for row in rows:
        h = row["hole"]
        nominal, tool, land = h["finished"], h["tool"], h["land"]
        check(
            h["drill"] == "through"
            and h["plate"] > 0
            and nominal > 0
            and nominal + 2 * h["plate"] == tool < land,
            "E_DRILL_MODEL",
        )
        check(
            (land - tool) / 2 == row["annulus_um"] and row["annulus_um"] >= 127,
            "E_LAND",
        )
        low = nominal - finished_error
        check(low > 0, "E_BORE")
        room = land - 2 * (radial + erosion)
        via.append(
            dict(
                at_um=h["at"],
                tool_margin_um=(room - tool - tool_plus) / 2 - ring,
                finished_margin_um=(room - nominal - finished_error) / 2 - ring,
                max_tool_over_um=room - tool - 2 * ring,
                max_finished_over_um=room - nominal - 2 * ring,
                min_bore_um=low,
                min_bore_margin_um=low - minimum,
                aspect_margin=aspect - high / low,
                max_extra_radial_loss_um=(
                    room - max(tool + tool_plus, nominal + finished_error)
                )
                / 2
                - ring,
            )
        )
        if row.get("component_terminal"):
            check(row["finish"] == "plated_open" and nominal == 1020, "E_PIN_DRILL")
            # Conservative single-post model. A 2-degree lean is evaluated
            # through the board thickness from the entry face, not free length.
            angle = math.radians(2)
            travel = high * math.tan(angle)
            projected = 640 * math.sqrt(2) / math.cos(angle)
            pins.append(
                dict(
                    pin=row["component_terminal"],
                    at_um=h["at"],
                    max_square_side_straight_um=(low - 2 * radial) / math.sqrt(2),
                    max_square_side_2deg_um=(low - 2 * (radial + travel))
                    * math.cos(angle)
                    / math.sqrt(2),
                    reference_straight_margin_um=(low - 640 * math.sqrt(2)) / 2
                    - radial,
                    reference_2deg_margin_um=(low - projected) / 2 - radial - travel,
                    required_finished_min_for_ref_2deg_um=projected
                    + 2 * (radial + travel),
                )
            )
    check(len(pins) < len(rows), "E_POPULATION")

    def minima(items):
        return {
            k: min(row[k] for row in items)
            for k in items[0]
            if k not in ("at_um", "pin")
        }

    limits = minima(via)
    pin = minima(pins) if pins else None
    if pins:
        pin["required_finished_min_for_ref_2deg_um"] = max(
            r["required_finished_min_for_ref_2deg_um"] for r in pins
        )
    return dict(
        hypotheses=scenario,
        holes=len(rows),
        header_pins=len(pins),
        relative_shift_bound_um=radial,
        minimum_ring_policy_um=ring,
        minimum_bore_policy_um=minimum,
        max_aspect_policy=aspect,
        limits=limits,
        ring_and_bore_model="WITHIN"
        if min(
            limits[k]
            for k in (
                "tool_margin_um",
                "finished_margin_um",
                "min_bore_margin_um",
                "aspect_margin",
            )
        )
        >= 0
        else "OUTSIDE",
        worst_tool_location_um=min(via, key=lambda v: v["tool_margin_um"])["at_um"],
        rigid_post_stress=pin,
        header_insertion="UNKNOWN" if pins else "NO_PTH_COMPONENTS",
    )


def balance(rows, size):
    check(len(rows) > 0 and len(size) == 2 and min(size) > 0, "E_FILL")
    result = []
    for row in rows:
        a, b = sorted(row["plane_fractions"])
        check(0 < a <= b <= 1, "E_FILL")
        result.append(
            dict(
                layers=row["layers"],
                board_delta_pp=100 * (b - a),
                denser_layer_delta_pct=100 * (b - a) / b,
                minimum_added_area_mm2_if_denser_basis=max(0, 0.85 * b - a)
                * math.prod(size)
                / 1e6,
            )
        )
    return dict(
        pairs=result,
        board_basis=all(r["board_delta_pp"] <= 15 for r in result),
        denser_basis=all(r["denser_layer_delta_pct"] <= 15 for r in result),
    )


def mutations(args, copper, size):
    from copy import deepcopy

    rejected = {}

    def invalid(name, fn, code):
        try:
            fn()
        except ValueError as exc:
            check(str(exc) == code, "E_MUTATION")
            rejected[name] = code
            return
        raise AssertionError(name)

    for label, v in (
        ("negative", -1),
        ("infinite", float("inf")),
        ("not_numeric", True),
    ):
        invalid(
            label, lambda: envelope(*args, **dict(TIGHT, tool_over_um=v)), "E_TOLERANCE"
        )
    for param, val, code in (
        ("tool", 0, "E_DRILL_MODEL"),
        ("plate", 0, "E_DRILL_MODEL"),
        ("land", 1, "E_DRILL_MODEL"),
        ("drill", "blind", "E_DRILL_MODEL"),
    ):
        x = deepcopy(args)
        x[0][0]["hole"][param] = val
        invalid(param, lambda: envelope(*x, **TIGHT), code)
    x = deepcopy(args)
    x[0][0]["annulus_um"] += 1
    invalid("wrong_annulus", lambda: envelope(*x, **TIGHT), "E_LAND")
    x = deepcopy(args)
    header = next((row for row in x[0] if row.get("component_terminal")), None)
    if header is None:
        header = x[0][0]
        header["component_terminal"] = "X1.1"
    header["finish"] = "tented_both_sides"
    invalid("tented_pin", lambda: envelope(*x, **TIGHT), "E_PIN_DRILL")
    invalid(
        "bore", lambda: envelope(*args, **dict(TIGHT, bore_error_um=2000)), "E_BORE"
    )
    invalid("missing_copper", lambda: balance([], size), "E_FILL")
    z = deepcopy(copper)
    z[0]["plane_fractions"][0] = 1.1
    invalid("excess_copper", lambda: balance(z, size), "E_FILL")
    tight = envelope(*args, **TIGHT)
    for key, metric in (
        ("tool_over_um", "tool_margin_um"),
        ("bore_error_um", "finished_margin_um"),
    ):
        boundary = tight["limits"][
            "max_tool_over_um" if key == "tool_over_um" else "max_finished_over_um"
        ]
        if boundary <= 1e-3:
            continue
        for direction in (-1, 1):
            observed = envelope(
                *args, **dict(TIGHT, **{key: boundary + direction * 1e-3})
            )
            check(
                math.isclose(
                    observed["limits"][metric], -direction * 0.0005, abs_tol=1e-9
                ),
                "E_BOUND",
            )
    for v in (0.1, 0.95):
        z = deepcopy(copper)
        for pair in z:
            pair["plane_fractions"] = [v, v]
        y = balance(z, size)
        check(y["board_basis"] and y["denser_basis"], "E_SYMMETRY")
    return dict(
        rejected=rejected,
        boundary_checks="both sides of residual ring bound",
        symmetric_fill_cases=2,
    )


def audit(package, mutate=False):
    p, sha = packet(package)
    d = provenance(p)
    win = window.audit(package)
    check(
        win["receipt_sha256"] == sha
        and win["board"] == d["board"]
        and win["revision"] == d["revision"],
        "E_REVIEW",
    )
    state = win["process"]
    m = p["cam/process"]
    common = p["receipt"]["execution"]["common"]
    rows = m["drill_table"]
    high = state["checks"]["board_high_um"]
    cap = state["checks"]["aspect_limit"]
    copper = state["checks"]["paired_copper"]
    size = p["design"]["board"]["size"]
    args = (
        rows,
        max(150, 1000 * common["min_finished_via_mm"]),
        m["policy"]["ring"],
        high,
        cap,
    )
    models = {
        label: envelope(*args, **cfg)
        for label, cfg in (
            ("prior_75", LEGACY),
            ("standard", STANDARD),
            ("dedicated", TIGHT),
            ("dedicated_plus_10um_edge_loss", dict(TIGHT, pad_loss_per_edge_um=10)),
            ("dedicated_plus_15um_edge_loss", dict(TIGHT, pad_loss_per_edge_um=15)),
        )
    }
    prior = state["checks"]["drill_summary"]
    effective = state["checks"].get("drill_target")
    expected = models["standard"] if effective else models["prior_75"]
    if effective:
        config = dict(STANDARD, pad_loss_per_edge_um=effective["pad_edge_loss_um"])
        model = envelope(*args, **config)
        check(
            model["ring_and_bore_model"] == "WITHIN"
            and math.isclose(
                model["limits"]["max_extra_radial_loss_um"],
                effective["margin_um"],
                abs_tol=1e-8,
            ),
            "E_OPERATIONAL_RING",
        )
        models["artwork_target"] = model
    for k, metric in (
        ("tool_margin_um", "shifted_enlarged_tool_ring_um"),
        ("finished_margin_um", "shifted_max_bore_ring_um"),
    ):
        check(
            math.isclose(expected["limits"][k] + args[2], prior[metric], abs_tol=1e-8),
            "E_LEGACY",
        )
    check(packet(package)[1] == sha, "E_REVISION_CHANGED")
    return dict(
        revision=d["revision"],
        board=d["board"],
        receipt_sha256=sha,
        cam_sha256=d["cam_sha256"],
        method_sha256=window.sha(Path(__file__).read_bytes()),
        window_method_sha256=win["method_sha256"],
        dependencies=win["dependencies"],
        nominal=state["nominal_design"],
        original_unresolved=state["unresolved"],
        model="Conservative radial annulus, separate drill and bore bounds; no addition of nominal plating twice.",
        units="um except where marked",
        sources=SOURCES,
        board_high_um=high,
        profiles=models,
        balance=balance(copper, size),
        controls_required=[
            "Supplier guide values are independent planning inputs, not a capability statement for this board.",
            "Tool oversize and relative drill-to-land shift require separate confirmation from finished bore position to panel datum.",
            "Modified artwork must pass a new independent read, including same-net slivers and plane continuity.",
            "Copper balance denominator requires a written DFM basis if results differ.",
            "Maximum post dimensions, relative pin position, entry alignment, sway and compliance remain unverified.",
        ],
        production="UNKNOWN",
        measured=False,
        qualified=False,
        tests=mutations(args, copper, size) if mutate else {},
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mutate", action="store_true")
    args = parser.parse_args()
    check(not args.out.resolve().is_relative_to(args.package.resolve()), "E_OUTPUT")
    report = audit(args.package, args.mutate)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    print(
        report["revision"],
        report["nominal"],
        [(k, v["ring_and_bore_model"]) for k, v in report["profiles"].items()],
        len(report["tests"].get("rejected", {})),
    )
