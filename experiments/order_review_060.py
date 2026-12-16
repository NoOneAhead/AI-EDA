"""Reconcile signed corners after an independent, exact cut-set replay.

This is a consumer of a *regenerated* RailResolution and its independent
analysis. It cannot promote uploads or accept evidence from another solve.
"""

from common_024 import read, sha
from sheet_review.ordered import axes, MODES, number
from sheet_review.plane import need
from rail_sign_058 import digest


def resolve_polar(src, study, ports, oracle):
    trial = study["trials"][-1]
    binder = trial["binding"]
    need(
        study["covered"] is True
        and trial["eligible"] is True
        and trial["mode"] == study["chosen"] == "polar"
        and study["operating_bound"] is False
        and study["changed_copper"] is False
        and binder["board"] == src["key"]
        and binder["routes_sha256"] == digest(src["routes"])
        and binder["source_sha256"] == study["source"] == oracle["source"],
        "unbound operator",
    )
    p, g, _, _ = axes(src)
    fields = {
        (m, label): "differential/" + m + "/VDDA_minus_" + label + "/lo"
        for m in MODES
        for label in p["low"]
    }
    spans = oracle["finest_uv"]
    for name in [*fields.values(), *("margin/vdda/" + m for m in MODES)]:
        need(
            spans[name] == [0.0, 0.0, 0.0],
            "reference does not prove a zero lower bound",
        )
    observed = set()
    rows = []
    for grid, proof, op in zip(
        trial["grids"], trial["zero_proofs"], ports["rows"], strict=True
    ):
        key = proof["matrix"]
        linkage = binder["matrices"][key]
        need(
            key not in observed
            and op["answer"] == grid["graph_identity"] == key
            and op["pitch"]
            == proof["pitch_um"]
            == grid["pitch_um"]
            == linkage["grid_um"]
            and grid["nodes"] == linkage["nodes"]
            and op["refine"] == linkage["refine"]
            and linkage["copper_c"] == 75
            and linkage["exe_sha256"] == study["engine"]
            and op["source"] == p["source"]
            and op["high"] == p["high"]
            and op["low"] == p["low"]
            and op["ground_reference"] == g["source"],
            "wrong matrix, terminals or temperature",
        )
        observed.add(key)
        data = proof["probe_zero"]
        need(data.keys() == set(fields.values()), "incomplete order probes")
        pending = grid["pending"]
        need(len(pending) == len(set(pending)), "duplicate uncertainty")
        decided = []
        for m in MODES:
            low = []
            for label in p["low"]:
                v = data[fields[m, label]]
                b = op["bounds"][label]
                need(
                    number(v["raw_uv"])
                    and number(v["exact_minimum_uv"])
                    and v["exact_minimum_uv"] == 0
                    and op["cuts"][label]["status"] == "ONE_BOUNDARY"
                    and op["kcl_positive"][label]["cut"] is True
                    and b["status"] == "NONNEGATIVE"
                    and not b["negative"]
                    and not b["uncertain"],
                    "unproven signed domain",
                )
                low.append(v["raw_uv"])
            tag = m + "_extreme_VDDA_ordering"
            need((tag in pending) == (min(low) < 0.0), "raw corner inconsistency")
            if tag in pending:
                decided.append(tag)
        # Keep every raw sign, original conflict and condition in the study.
        # A new copper domain, active sink, reverse drive or temperature needs
        # its own proof. An ineligible operator never gets this credit.
        rows.append(
            dict(
                matrix=key,
                pitch_um=op["pitch"],
                raw_pending=pending,
                order_in_model=decided,
                remaining=[k for k in pending if k not in decided],
            )
        )
    need(observed == binder["matrices"].keys() and len(rows) >= 2, "incomplete replay")
    return rows


def bind(project, study):
    folder = project / "physical"
    base = folder / "accuracy"
    pkg = project / "cold/initial/package"
    need(
        sha(pkg / "source.json") == study["source"]
        and sha(pkg / "receipt.json") == study["receipt"]
        and read(pkg / "receipt.json")["revision"] == study["revision"]
        and sha(base / "reference.json") == study["reference"]
        and read(folder / "dc_resolution.json") == study,
        "review revision",
    )
    if study["chosen"] != "polar" or not study["covered"]:
        return dict(applied=False, rows=[])
    trial = study["trials"][-1]
    need(
        sha(base / "ports.json") == trial["audits"]["ports"],
        "changed independent proof",
    )
    rows = resolve_polar(
        read(pkg / "source.json"),
        study,
        read(base / "ports.json"),
        read(base / "reference.json"),
    )
    return dict(
        applied=True,
        rows=rows,
        scope="75 C isothermal sheet only. Same nonnegative banks and terminals. No startup, package, temperature or reverse current proof.",
    )


def controls(project):
    from copy import deepcopy

    root = project / "physical"
    data = [
        read(f)
        for f in (
            project / "cold/initial/package/source.json",
            root / "dc_resolution.json",
            root / "accuracy/ports.json",
            root / "accuracy/reference.json",
        )
    ]
    cases = {}

    def reject(tag, fn):
        src, s, p, oracle = deepcopy(data)
        trial = s["trials"][-1]
        row = trial["grids"][0]
        orig = trial["zero_proofs"][0]
        pin = next(iter(p["rows"][0]["low"]))
        line = next(iter(orig["probe_zero"]))
        fn(src, trial, row, orig, p["rows"][0], oracle, pin, line)
        try:
            resolve_polar(src, s, p, oracle)
        except ValueError as error:
            cases[tag] = str(error)
        else:
            raise ValueError("accepted: " + tag)

    def edits():
        yield (
            "contact changed",
            lambda d, t, r, z, p, o, pin, k: p["low"].update({pin: "unknown"}),
        )
        yield (
            "ground changed",
            lambda d, t, r, z, p, o, pin, k: p.update(ground_reference=p["source"]),
        )
        yield "matrix", lambda d, t, r, z, p, o, pin, k: p.update(answer="0" * 64)
        yield (
            "material temperature",
            lambda d, t, r, z, p, o, pin, k: t["binding"]["matrices"][
                z["matrix"]
            ].update(copper_c=50),
        )
        yield (
            "routing",
            lambda d, t, r, z, p, o, pin, k: t["binding"].update(
                routes_sha256="f" * 64
            ),
        )
        yield (
            "repeated grade",
            lambda d, t, r, z, p, o, pin, k: t["zero_proofs"].reverse(),
        )
        yield (
            "missing endpoint",
            lambda d, t, r, z, p, o, pin, k: z["probe_zero"].pop(k),
        )
        yield (
            "uncertainty",
            lambda d, t, r, z, p, o, pin, k: p["bounds"][pin].update(
                uncertain=[p["high"]]
            ),
        )
        yield (
            "cut absent",
            lambda d, t, r, z, p, o, pin, k: p["kcl_positive"][pin].update(cut=False),
        )
        yield (
            "negative lower",
            lambda d, t, r, z, p, o, pin, k: z["probe_zero"][k].update(
                exact_minimum_uv=-1e-320
            ),
        )
        yield (
            "cut absent in geometry",
            lambda d, t, r, z, p, o, pin, k: p["cuts"][pin].update(status="NONE"),
        )
        yield "lost raw", lambda d, t, r, z, p, o, pin, k: r.update(pending=[])
        yield (
            "reference",
            lambda d, t, r, z, p, o, pin, k: o["finest_uv"].update(
                {k: [-1e-100, 0.0, 0.0]}
            ),
        )
        yield "no clearance", lambda d, t, r, z, p, o, pin, k: t.update(eligible=False)

    for k, f in edits():
        reject(k, f)
    src, s, p, oracle = deepcopy(data)
    for grid in s["trials"][-1]["grids"]:
        grid["pending"].append("reverse_current")
    rows = resolve_polar(src, s, p, oracle)
    need(
        all("reverse_current" in v["remaining"] for v in rows),
        "unrelated unknown cleared",
    )
    return cases
