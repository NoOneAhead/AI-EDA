"""Re-sign changed route suffixes in memory; no solver, artwork or file writes."""
from copy import deepcopy
from pathlib import Path

from buck_copper import before_access
from inner_mesh import undo_inner_mesh, _clear, _reach
from peer_origin_061 import digest, need
from sparse_balance import undo_balance


def controls(s, root=Path(".")):
    rows = before_access(s)
    out = {}

    def reject(name, why, fn):
        try:
            fn()
        except ValueError as exc:
            need(str(exc) == why, f"{name}: {exc}")
            out[name] = why
        else:
            raise ValueError(f"accepted {name}")

    for key, undo in (("inner_mesh", undo_inner_mesh), ("balance", undo_balance)):
        log = s[key]
        label = "mesh" if key == "inner_mesh" else "bridge"
        net = s["board"]["ground"]

        def attempt(case, why):
            q = deepcopy(log)
            row = deepcopy(rows[net])
            rr = {**rows, net:row}
            if case == "claim":
                q["qualified"] = True
            elif case == "revision":
                q["before_sha256"] = "0"*64
            elif case == "rollback":
                q.update(status="baseline_retained", reason="scope", layers=[], bridges=[])
            elif case == "offsets":
                first = q["layers"][0]
                first.update(offsets=first["offsets"]-1, feasible=1)
            elif case == "undercount":
                search = q["search"][0]["search"]
                search["generated"] = search["clear"]
            elif case == "truncated":
                search = q["search"][0]["search"]
                search["truncated"] = not search["truncated"]
            elif case == "percentage":
                q["after"]["board_pp"] += 1
                for entry in q["search"]:
                    if entry["step_um"] == q["step_um"]:
                        entry["after"] = deepcopy(q["after"])
            elif case == "tie":
                q["search"][0]["after"] = deepcopy(q["after"])
            elif case == "stale":
                row["lines"][0][0][0] += 1
            elif case == "anchors":
                q["layers"][-1]["anchors_um"].pop()
            elif case == "reuse":
                pair = q["bridges"][0]["anchors"]
                pair[-1] = pair[0]
            elif case == "endpoint":
                q["bridges"][0]["points"][0][0] += 2
                row["lines"][q["start"]][0][0] += 2
            elif case == "peak":
                q["layers"][-1]["max_distance_x2_um"] += 1
            elif case == "length":
                q["bridges"][0]["length_um"] += 2
            elif case == "area":
                q["added_area_mm2"] += 10
            elif case == "layer":
                row["lines"][-1][2] = 1
            elif case == "width":
                row.setdefault("width_um", {})[str(len(row["lines"])-1)] = s["board"]["line"]
            else:
                raise AssertionError(case)
            if log["status"] != "baseline_retained" and case != "rollback":
                item = q["layers"][-1] if key == "inner_mesh" else q
                item["append_sha256"] = digest(row["lines"][item["start"]:])
            q["after_sha256"] = digest(list(rr.values()))
            reject(f"{label}_{case}", why, lambda: undo({**s,key:q}, rr, root))

        attempt("claim", f"{label} revision")
        attempt("revision", f"{label} revision")
        if log["status"] != "baseline_retained":
            attempt("rollback", f"{label} rollback")
            if key == "inner_mesh":
                attempt("offsets", "mesh budget")
                attempt("anchors", "mesh anchor" if len(log["layers"][-1]["anchors_um"]) == 2 else "mesh leaves")
                attempt("peak", "mesh path length")
                attempt("layer", "mesh slice")
                attempt("width", "mesh slice")
                attempt("stale", "unreported mesh edit")
            else:
                if log["search"][0]["search"]["generated"] > log["search"][0]["search"]["clear"]:
                    attempt("undercount", "bridge generation")
                attempt("truncated", "bridge generation")
                attempt("percentage", "bridge percentage")
                if log["search"][0]["step_um"] != log["step_um"] and "after" in log["search"][0]:
                    attempt("tie", "bridge ranking")
                attempt("reuse", "bridge anchor type or reuse")
                attempt("endpoint", "bridge endpoints")
                attempt("length", "bridge length")
                attempt("layer", "bridge copper mismatch")
                attempt("width", "bridge suffix")
                attempt("area", "bridge area delta")
                attempt("stale", "undeclared bridge edit")
        undo(s,rows,root)

    # Unit witness: a non-planar edit must cost at least one trial.
    # Only a real via may be named by an edit. Removing all vias in a
    # preliminary planar replacement does not spend a local-search trial.
    from buck_copper import seams
    pre = dict(net="N", lines=[[[0,0],[20,0],1]], probe=None, vias=[])
    post = dict(pre, lines=[[[0,0],[18,0],1]])
    action = dict(net="N", kind="Trace(0)", before=1, after=0, delta_um=-2)
    report = dict(tried=0, edits=[action], before_sha256=digest([pre]), after_sha256=digest([post]))
    def replay():
        deck = dict(surface=report, before_surface=[pre])
        seams(deck, {"N": post}, {})
    reject("zero_search", "protected seam edit", replay)
    report["tried"] = 1
    action["kind"] = "Hole(0)"
    reject("invented_drill", "signal via index", replay)
    report["tried"] = 0
    pre["vias"] = [{"at":[0,0]}]
    report["before_sha256"] = digest([pre])
    action.update(kind="planar",removed_vias=1)
    replay()

    a,b,c,d,e,f,k = (0,0),(2,0),(4,0),(2,2),(4,2),(4,4),(2,4)
    line = [(a,b),(b,c)]
    loop = [(d,e),(e,f),(k,f),(d,k)]
    reject("lobe","single-contact mesh lobe",lambda: _reach(line+[(b,d)]+loop,[a,c]))
    reject("isolated","floating mesh",lambda: _reach(line+loop,[a,c]))
    reject("crossing","incidental mesh contact",lambda: _clear([((0,2),(4,2)),((2,0),(2,4))],{},set(),2,1))
    need(_reach([(a,c)],[a,c]) == (4,4), "interior extremum")
    return out
