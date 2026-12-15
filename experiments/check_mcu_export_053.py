"""Counterexamples and port-energy checks for static-high comparison only."""

from argparse import ArgumentParser
from copy import deepcopy
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path

from mcu_export_053 import generate, verify, digest, need, same


def mutations(src, design):
    before = digest(src), digest(design)
    old, trial, proof = generate(src, design)
    rejected = []

    def test(label, fun):
        try:
            fun()
        except (ValueError, KeyError):
            rejected.append(label)
        else:
            raise ValueError("mutation accepted " + label)

    for label, key, value in (
        ("drop", "max_drop_fraction", 0.5),
        ("budget", "max_rise_c", 40),
        ("h", "h_w_m2k", 9),
        ("pitch", "pitch_um", 400),
        ("ambient", "ambient_c", 0),
    ):
        damaged = deepcopy(trial)
        damaged["conditions"][key] = value
        test(label, lambda damaged=damaged: verify(old, damaged, proof))
    damaged = deepcopy(trial)
    damaged["conditions"]["loads"][0]["amps"] *= 0.99
    test("change_input_current", lambda: verify(old, damaged, proof))
    damaged = deepcopy(trial)
    account = proof["account"]
    first = account["paths"][0]
    damaged["conditions"]["watts"][first["supply"]] += first["source_w"]
    test("duplicate_source_heat", lambda: verify(old, damaged, proof))
    damaged = deepcopy(trial)
    watts = damaged["conditions"]["watts"]
    watts[first["supply"]] += watts.pop(first["io"])
    test("same_total_wrong_pad", lambda: verify(old, damaged, proof))
    damaged = deepcopy(proof)
    damaged["account"]["off_board_w"] *= 0.5
    test("invented_receiver_power", lambda: verify(old, trial, damaged))
    changed = deepcopy(src)
    changed["supply_audit"]["source"]["controller"]["io_source_test_ma"] = 20
    test("invalid_T54_row", lambda: generate(changed, design))
    changed = deepcopy(src)
    changed["supply_audit"]["supply_groups"]["outputs"][1]["return"] = "X.3"
    test("wrong_header", lambda: generate(changed, design))
    for label in (
        "lost_segment",
        "duplicated_segment",
        "zero_width",
        "width_index",
        "missing_barrel",
    ):
        changed = deepcopy(src)
        route = next(r for r in changed["routes"] if r["net"] == first["net"])
        if label == "lost_segment":
            route["lines"].pop(0)
        elif label == "duplicated_segment":
            route["lines"].append(route["lines"][0])
        elif label == "zero_width":
            route["width_um"] = {"0": 0}
        elif label == "width_index":
            route["width_um"] = {str(len(route["lines"])): 150}
        else:
            route["vias"].pop()
        # Update geometry and its receipt together to isolate chain checks.
        changed["timing"]["routes_sha256"] = digest(changed["routes"])
        variant = {**design, "routes": changed["routes"]}
        test(label, lambda changed=changed, variant=variant: generate(changed, variant))
    if "header_design" in src:
        from mcu_export_053 import wire

        contact = proof["ports"][0]
        for fault in ("barrel_on_smt", "other_face", "unreviewed_pad"):
            board = deepcopy(old)
            part = next(
                p
                for p in board["board"]["parts"]
                if p["id"] == contact["header"].split(".")[0]
            )
            if fault == "barrel_on_smt":
                part["package"]["lands"][contact["header"].split(".")[1]]["pth_um"] = [
                    390,
                    350,
                    20,
                ]
            elif fault == "other_face":
                part["bottom"] = True
            else:
                part["mpn"] = "unknown"
            test(fault, lambda board=board: wire(board, contact))
    need(before == (digest(src), digest(design)), "changed input")
    return rejected


def check_answer(q, answer, key):
    c = q["conditions"]
    need(
        answer["board"] == key
        and answer["pitch_um"] == c["pitch_um"]
        and answer.get("plane_refinement", 1) == c["plane_refinement"]
        and answer["basis"] == c["basis"]
        and answer.get("heat_model", "point") == c["heat_model"]
        and answer["converged"]
        and not answer["qualified"]
        and answer.get("mesh_qualified", False if c["heat_model"] == "point" else None)
        is False
        and not answer["measured"],
        "answer identity",
    )
    rise = answer["max_rise_k"]
    point, layer, _ = answer["hotspot"]
    board = q["board"]
    need(
        type(answer["iterations"]) is int
        and answer["iterations"] > 0
        and answer.get("production", False) is False
        and type(layer) is int
        and 1 <= layer <= len(board["copper"])
        and len(point) == 2
        and all(0 <= x < limit for x, limit in zip(point, board["size"], strict=True))
        and 0 <= rise < float("inf"),
        "thermal iterations, temperature or hotspot outside board",
    )
    same(answer["hotspot"][2], rise + c["ambient_c"], "hotspot")
    same(answer["thermal_margin_k"], c["max_rise_c"] - rise, "thermal margin")
    rail_ok = True
    copper = 0.0
    for term, load in zip(answer["terminals"], c["loads"], strict=True):
        need(
            load["sink"] == term["sink"] and load["source"] == term["source"],
            "load endpoints",
        )
        dv = (term["feed_mv"] + term["return_mv"]) * 1e-3
        copper += load["amps"] * dv
        same(term["actual_v"], load["voltage_v"] - dv, "voltage")
        same(
            term["drop_margin_mv"],
            1000 * (load["voltage_v"] * c["max_drop_fraction"] - abs(dv)),
            "rail margin",
        )
        if term["drop_margin_mv"] < 0:
            rail_ok = False
        if load["sink"][0].split(".")[0].startswith("U"):
            need(term["actual_v"] >= 2.7, "T54 supply precondition")
    same(copper, answer["copper_w"], "shared return copper")
    need(
        isfinite(answer["balance_w"]) and abs(answer["balance_w"]) < 1e-6,
        "heat balance",
    )
    need(answer["ok"] is (rail_ok and rise <= c["max_rise_c"]), "false passing status")
    need(
        answer["status"] == ("screened" if answer["ok"] else "limit_exceeded"),
        "answer status",
    )
    return dict(
        ok=answer["ok"],
        rise_k=rise,
        delta_to_limit_k=c["max_rise_c"] - rise,
        hotspot=answer["hotspot"],
        copper_w=copper,
        pad_w=sum(c["watts"].values()),
        heat_total_w=sum(c["watts"].values()) + copper,
        balance_w=answer["balance_w"],
    )


def inspect(src, design, folder):
    q = json.loads((folder / "request.json").read_bytes())
    answer = json.loads((folder / "answer.json").read_bytes())
    c = q["conditions"]
    old, trial, proof = generate(
        src, design, c["h_w_m2k"], c["pitch_um"], c["plane_refinement"]
    )
    need(q["board"] == src["board"] and q["op"] == "rail_audit", "board or operation")
    modes = {"original": old["conditions"], "CMOS_high_export": trial["conditions"]}
    mode = next((k for k, v in modes.items() if c == v), None)
    need(mode is not None, "unknown comparison")
    variant = q["routes"] != old["routes"]
    if variant:
        expected = {r["net"]: r for r in old["routes"]}
        actual = {r["net"]: r for r in q["routes"]}
        need(
            actual.keys() == expected.keys()
            and len(actual) == len(q["routes"])
            and {n for n in actual if actual[n] != expected[n]}
            == {q["board"]["ground"]},
            "different signal geometry",
        )
    return dict(
        request_sha256=sha256((folder / "request.json").read_bytes()).hexdigest(),
        answer_sha256=sha256((folder / "answer.json").read_bytes()).hexdigest(),
        routes_sha256=digest(q["routes"]),
        ground_variant=variant,
        mode=mode,
        pitch_um=c["pitch_um"],
        refine=c["plane_refinement"],
        h=c["h_w_m2k"],
        **check_answer(q, answer, proof["board"]),
    )


def main():
    p = ArgumentParser()
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--design", type=Path, required=True)
    p.add_argument("--saved", type=Path, nargs="*", default=[])
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    src = json.loads(a.source.read_bytes())
    design = json.loads(a.design.read_bytes())
    rejected = mutations(src, design)
    reports = [inspect(src, design, d) for d in a.saved]
    need(
        len(set(x["request_sha256"] for x in reports)) == len(reports),
        "duplicate request",
    )
    result = dict(
        source_sha256=sha256(a.source.read_bytes()).hexdigest(),
        design_sha256=sha256(a.design.read_bytes()).hexdigest(),
        rejected=rejected,
        records=reports,
        qualified=False,
        measured=False,
        actual_load_known=False,
    )
    with a.out.open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False, indent=2)
    print(
        json.dumps(
            dict(
                mutations=len(rejected),
                solves=len(reports),
                exceeded=sum(not row["ok"] for row in reports),
                qualified=False,
            )
        )
    )


if __name__ == "__main__":
    main()
