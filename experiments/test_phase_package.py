"""Re-index temporary copies and verify the same design and its electrical declarations."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

import carrier_physical_061 as physical
import peer_origin_061 as peer
import phase_erc as ec
import phase_origin
from common_024 import read, sha, save
from buck_copper import before_access
from power_face import undo_power_face

ROOT = Path(".")
CHECK = Path(__file__).resolve().parent


def tamper_width(s):
    rows = before_access(s)
    if "inner_mesh" in s:
        from inner_mesh import undo_inner_mesh
        from sparse_balance import undo_balance
        from power_face import undo_joints

        undo_inner_mesh(s, rows, ROOT)
        undo_balance(s, rows, ROOT)
        undo_joints(s, rows, ROOT)
    refused = []
    for j, edit in enumerate(s["power_face"]["edits"]):
        if edit["from_um"] is None:
            continue
        bad, routes = deepcopy(s), deepcopy(rows)
        target = bad["power_face"]["edits"][j]
        target["width_um"] += 2
        target["gap_ceil_um"] += 1
        routes[target["net"]]["width_um"][str(target["index"])] += 2
        bad["power_face"]["after_sha256"] = peer.digest(list(routes.values()))
        try:
            undo_power_face(bad, routes, ROOT)
        except ValueError as err:
            assert str(err) == "no matching pre-edit return slit"
            refused.append(edit["index"])
        else:
            raise AssertionError("accepted re-signed gap and width")
    return refused


def verify_repairs(s):
    """Use the final deck to check modified repair claims even after re-indexing."""
    if "inner_mesh" not in s:
        return {}
    from test_inner_mesh import controls
    from inner_mesh import undo_inner_mesh
    from sparse_balance import undo_balance
    from power_face import undo_joints

    result = controls(s, ROOT)
    rows = before_access(s)
    undo_inner_mesh(s, rows, ROOT)
    undo_balance(s, rows, ROOT)
    edits = s["joints"]["edits"]
    by_kind = {e["kind"]: i for i, e in enumerate(edits)}
    for kind, i in by_kind.items():
        test = deepcopy(s)
        bad = test["joints"]["edits"][i]
        if kind == "slide":
            bad["delta_um"] = [-v for v in bad["delta_um"]]
        elif kind == "strap":
            bad["advance_um"] += 1
        else:
            bad["radial_um"] += 1
        try:
            undo_joints(test, deepcopy(rows), ROOT)
        except ValueError as exc:
            result["wrong_" + kind] = str(exc)
        else:
            raise AssertionError("accepted altered " + kind)
    return result


def variations(source, receipt):
    sol = source["solution"]
    stencil = source["stencil"]
    row = stencil["changed"][0]["update"]
    cap = next(x for x in source["request"]["board"]["parts"] if x["id"] == "CFF")
    ff = next(x for x in source["request"]["board"]["parts"] if x["id"] == "FF")
    act = sol["append"]["edits"]
    faults = source["review"]["dynamic"]

    def wrong_pair():
        # Repaired boards may already have one of the two paths. Select
        # another declared pair independently of the number of edits.
        if not act:
            act.append(dict(source="", target="", index=-1))
        other = next(pair for pair in sol["bypass"]
                     if pair["from"] != act[0]["source"] and pair["to"] != act[0]["target"])
        act[0].update(source=other["from"], target=other["to"])

    return {
        "roundtrip": lambda: None,
        **({
            "initial_via": lambda: source["initial"]["solution"].update(via=-1),
            "initial_length": lambda: source["initial"]["solution"].update(length_um=-1),
            "initial_work": lambda: source["initial"]["copper"].update(work=-1),
            "initial_revision": lambda: source["initial"]["solution"].update(revision="0"*64),
            "initial_history": lambda: receipt["earlier_attempts"].append({"stage": "unrecorded"}),
            "initial_report": lambda: source["initial"]["solution"].update(selected=-1),
            "initial_remaining": lambda: source["initial"]["solution"]["diagnostic"].update(remaining=-1),
            "initial_layers": lambda: source["initial"]["solution"]["layer_um"].__setitem__(0, -1),
        } if "stock" in source else {}),
        "stencil_area": lambda: row.update(total_um2=-1),
        "stencil_rule": lambda: stencil.update(rule_sha256="0" * 64),
        "stencil_old": lambda: row["before"][0].__setitem__(2, 1520),
        "stencil_missing": lambda: stencil["changed"].pop(),
        "stencil_changed": lambda: row["after"][0].__setitem__(2, 1500),
        "stencil_qualification": lambda: stencil.update(qualified=True),
        "stencil_unresolved_false": lambda: stencil.update(unresolved=False),
        "stencil_release": lambda: stencil.update(release=True),
        "lost_hold": lambda: source["holds"].remove("measurement_trip_overlap"),
        "scope": lambda: source.update(release=True),
        "fault_qualification": lambda: faults["summary"].update(qualified=True),
        "fault_path": lambda: faults["rows"][0].update(path=["AIU", "UDU"]),
        "fault_detector": lambda: faults["request"]["chain"]["detectors"][0].update(delay_s=0),
        "v33_recovery": lambda: source["review"]["undervoltage"][2].update(startup_margin_v=1.0),
        "wrong_bypass": lambda: sol["bypass"][0].update(upper_um=1),
        "wrong_pair": wrong_pair,
        "stale_trunks": lambda: sol["append"]["trunks"].update(paths=[]),
        "stale_summary": lambda: source.update(copper=source["initial"]["copper"]),
        "stale_dft": lambda: sol["dft"].update(routes=source["initial"]["solution"]["routes"]),
        "dft_claim": lambda: sol["dft"].update(qualified=True, measured=True),
        "audit_claim": lambda: source["initial"]["audit"].update(qualified=True),
        "initial_role": lambda: ff["package"]["sites"][0].__setitem__(2, "source"),
        "initial_stencil": lambda: cap["package"]["lands"]["1"].update(paste=[100, 100]),
        "initial_width": lambda: source["request"]["board"]["rules"]["width_um"].update(BUS=20),
        "projection_pass": lambda: receipt["projection"].update(electrical_pass=True),
        "projection_claim": lambda: receipt["projection"].update(measured=True, qualified=True),
    }


def check(source_dir):
    pkg = source_dir / "package"
    d, source, receipt, binding = physical.package(pkg)
    query = read(source_dir / "input.json")
    original = peer.inspect(pkg, query, mutate=False, root=ROOT)
    electrical = ec.audit(pkg, True, ROOT)
    stage_controls = phase_origin.origin(
        ROOT, receipt, source, d, read(pkg / "review.json"), query, True
    )[1]
    audit = dict(
        binding=binding,
        original=original["phase"],
        hold=source["holds"],
        checked=electrical["assembly"],
        bypass=electrical["m14"]["rows"],
        ratings=electrical["application"]["status"],
        faults=electrical["faults"]["fault_counts"],
        upstream=read(pkg / "review.json")["holds"],
        controls=electrical["rejected"],
        stage_controls=stage_controls,
        re_signed_width=tamper_width(source["solution"]),
        repairs=verify_repairs(source["solution"]),
        tested_sha256={name: sha(CHECK / name) for name in ("phase_erc.py", "phase_origin.py", "power_face.py")},
    )
    accepted = {}
    rejected = {}
    with TemporaryDirectory() as temp:
        target = Path(temp) / "package"
        shutil.copytree(pkg, target)
        reply = read(source_dir / "stdout.json")
        for name in variations(source, receipt):
            src, idx = deepcopy(source), deepcopy(receipt)
            variations(src, idx)[name]()
            if src["request"] != source["request"]:
                src["revision"] = ec.digest(src["request"])
            if src["holds"] != source["holds"]:
                idx["holds"] = src["holds"]
                idx["evidence_gaps"] = [v for v in idx["evidence_gaps"] if v != "measurement_trip_overlap"]
            save(target / "source.json", src)
            idx["entries"]["source.json"] = sha(target / "source.json")
            save(target / "receipt.json", idx)
            save(
                target.parent / "stdout.json",
                dict(
                    reply,
                    receipt=idx,
                    receipt_sha256=sha(target / "receipt.json"),
                    evidence_gaps=idx["evidence_gaps"],
                ),
            )
            try:
                peer.inspect(target, query, mutate=False, root=ROOT)
                z = ec.audit(target, False, ROOT)
                accepted[name] = [z["status"], z["m14"]["status"], z["application"]["status"]]
            except (ValueError, AssertionError) as e:
                rejected[name] = str(e)
    if not accepted.pop("roundtrip", None):
        raise RuntimeError(rejected["roundtrip"])
    return dict(
        **audit,
        accepted=accepted,
        rejected=rejected,
        scope="Only peer_origin.inspect and phase_erc.audit on local re-indexed copies, no matrix grading or score. No external signed receipt changes.",
    )


if __name__ == "__main__":
    import argparse
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("initial", type=Path)
    result = check(cli.parse_args().initial)
    assert not result["accepted"], result["accepted"]
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
