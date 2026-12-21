"""Re-sign changed route suffixes in memory; no solver, artwork or file writes."""
from copy import deepcopy
from pathlib import Path

from buck_copper import before_access
from inner_mesh import undo_inner_mesh, _clear, _reach
from peer_origin_061 import digest, need
from sparse_balance import undo_balance


def controls(s, root=Path(".")):
    fixed = "ground_fill_width_um" in s["board"]["rules"]
    rows = before_access(s, bends=fixed)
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
            elif case == "junctions":
                q["layers"][-1]["joint_sha256"] = "0"*64
            elif case == "joint_count":
                q["layers"][-1]["joint_count"] -= 1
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
            attempt("rollback", "inner ground scope" if fixed and key == "inner_mesh" else f"{label} rollback")
            if key == "inner_mesh":
                attempt("offsets", "mesh budget")
                attempt("anchors", "mesh anchor" if len(log["layers"][-1]["anchors_um"]) == 2 else "mesh leaves")
                attempt("peak", "mesh path length")
                attempt("layer", "mesh slice")
                attempt("width", "mesh local width" if fixed else "mesh slice")
                if fixed:
                    attempt("junctions", "mesh junction graph")
                    count = log["layers"][-1]
                    attempt("joint_count", "mesh junction count or overlap" if count["joint_count"] > count["count"]
                            else "mesh emitted strokes")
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
                attempt("width", "bridge width binding" if fixed else "bridge suffix")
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


def plane_controls():
    from carrier_window_061 import plane_necks

    face = (True, "rect", 4000, 2000, (0, 0), None)

    def cut(x, diameter=668):
        return (False, "round", diameter, diameter, (x, 0), None)

    need(not plane_necks({2: (face, [])}), "unperforated layer")
    for gap in [103, 104]:
        data = {2: (face, [cut(-334), cut(334+gap)]),
                4: (face, [cut(2000-334-gap)]),
                5: (face, [cut(-333, 666), cut(334+gap)])}
        result = plane_necks(data)
        need([r["width_um"] for r in result] == [gap]*3
             and result[1]["other_um"] is None, "pair and edge measurements")


def withdrawn_plane(folder, case, report, rebuilt):
    from common_024 import read, sha
    from math import isclose

    log = read(folder / "comparison.json")
    row = log["snapshots"][case]
    observed = folder / f"{case}.json"
    before = read(report)
    need(log["counted_as_pass"] is False and sha(report) == row["previous_sha256"]
         and sha(observed) == row["plane_readback_sha256"]
         and before["identity"] == rebuilt["identity"] == read(observed)["identity"]
         and row["revision"] == rebuilt["identity"]["revision"]
         and before["checks"]["M09"]["status"] == row["previous_m09"], "prior artwork")
    m = rebuilt["checks"]["M09"]
    need(m == read(observed)["checks"]["M09"]
         and rebuilt["geometry_drc"] == row["geometry_drc"]
         and (m["status"], m["failures"], m["gaps"]) == (row["m09"], row["failures"], row["gaps"]),
         f"plane fixture {case}")
    if "fine_screen" in m["profile"]:
        gate = m["profile"]["inspection"]
        need(gate["joint_design"]["status"] == gate["conditional_design"]
             == ("FAIL" if m["failures"] else "PASS"), "joint plane verdict")
    web = min(r["width_um"] for r in m["geometry"]["plane_necks"])
    need(isclose(web, row["min_plane_web_um"], rel_tol=0, abs_tol=1e-8), "plane measurement")
    return m


def review_archived_planes(root):
    import json
    from common_024 import enc, read, sha
    from general_fab_061 import audit

    plane_controls()
    folder = root / "attempts/plane"
    snapshots = root / "l8/signed23"
    log = read(folder / "comparison.json")
    need(read(snapshots / "summary.json")["engine"] == log["prior_engine"], "prior program")
    direct = read(folder / "direct.json")
    need(sha(folder / "direct.json") == log["direct_search_sha256"]
         and direct["written"] is False and direct["status"] == "blocked"
         and direct["connected"] + len(direct["open"]) == direct["nets"]
         and direct["open"], "first direct search")
    for case, expected in (("9","FAIL"), ("11","FAIL"), ("15","PASS")):
        source = snapshots / case
        fresh = json.loads(enc(audit(source / "cold/initial/package", False, require_pressure=True)))
        m = withdrawn_plane(folder, case, source / "manufacturing.json", fresh)
        need(m["status"] == expected and ("etched_plane_web_um" in m["failures"]) == (expected == "FAIL")
             and ("etched_line_um" in m["failures"]) == (case == "9"), "superseded plane decisions")
        print("plane", case, m["status"], m["failures"], flush=True)


def review_archived_layers(peers):
    """Reopen the withdrawn positive results and their historical controls."""
    import json

    from common_024 import enc, read, sha
    from general_fab_061 import audit

    folder = Path("output/development/public-l3/attempts/inner")
    review_archived_planes(folder.parent.parent)
    log = read(folder / "comparison.json")
    need(log["counted_as_pass"] is False, "withdrawn receipts")
    need(set(log["expanded"]) == {"11", "15"} and set(log["historical"]) == {"9", "11", "12", "15"},
         "inner-layer regression cases")
    for group in ("expanded", "historical"):
        for case, row in log[group].items():
            box = folder / case
            if group == "expanded":
                pkg = box / "initial" / "package"
                original = box / "superseded-manufacturing.json"
                need(sha(original) == log["ordinary"][case]["sha256"]
                     and read(original)["identity"]["revision"] == row["revision"]
                     and read(original)["checks"]["M09"]["status"] == "PASS"
                     and row["M09"] == "UNKNOWN", "withdrawn scope")
                report = box / "expanded.json"
            else:
                pkg = peers / case / "cold" / "initial" / "package"
                report = folder / f"v073-{case}.json"
            need(sha(report) == row["sha256"], "layer fixture digest")
            rebuilt = json.loads(enc(audit(pkg, False)))
            actual = rebuilt["checks"]["M09"]
            snapshot = read(report)
            need(rebuilt["identity"] == snapshot["identity"]
                 and rebuilt["identity"]["revision"] == row["revision"], "archived layer revision")
            if group == "expanded":
                withdrawn_plane(folder.parent / "plane", "initial"+case, report, rebuilt)
            else:
                need(actual == snapshot["checks"]["M09"], f"inner-layer regression {group} {case}")
            copper = actual["geometry"]
            counts = (len(copper["open_slits"]), len(copper["cavities"]))
            need(counts == (row["slit_observations"], row["small_cavities"])
                 and actual["gaps"] == row["gaps"]
                 and snapshot["checks"]["M09"]["status"] == row["M09"],
                 "layer observation count")
            print(group, case, actual["status"], *counts, flush=True)


def review_archived_contacts(folder):
    """Keep the frozen contact study and replay a second, wider measurement."""
    import json

    from common_024 import enc, read, sha
    from general_fab_061 import audit

    record = Path("output/development/public-l3/attempts/inner/contact-additions.json")
    evidence = read(record)["evidence"]
    base = folder / "original/cold/initial/package"
    for variant in ("original", "single", "triple"):
        original = variant == "original"
        root = folder / variant
        pkg = base if original else root / "initial/package"
        old = root / ("manufacturing.json" if original else "fab.json")
        expected = read(old)
        preserved = evidence[variant]
        need(sha(old) == preserved["original"]
             and expected["identity"]["revision"] == preserved["revision"], "contact identity")
        # Equal counts need not imply identical floating-point areas.
        # Bind each additional witness to its own frozen board.
        extra = preserved["extra"]
        layers = len(read(pkg / "design.json")["board"]["copper"])
        geo = expected["checks"]["M09"]["geometry"]
        for key in ("open_slits", "cavities"):
            need(extra[key] and all(1 < x["layer"] < layers for x in extra[key])
                 and all(x["layer"] in (1, layers) for x in geo[key]), "archive layer scope")
            geo[key] = sorted(geo[key] + extra[key], key=lambda x: x["layer"])
        fresh = audit(pkg, True, require_pressure=True, stitch_base=None if original else base)
        need(json.loads(enc(fresh)) == expected, f"expanded contact replay {variant}")
        print(variant, fresh["checks"]["M09"]["status"], len(geo["open_slits"]),
              len(geo["cavities"]), flush=True)


if __name__ == "__main__":
    review_archived_layers(Path("output/v0.73.0/project73/peers"))
    review_archived_contacts(Path("output/development/contacts"))
