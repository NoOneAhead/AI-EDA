"""Trace auxiliary power, signal repairs and test access on the same routed copper."""
from copy import deepcopy
from pathlib import Path

from buck_copper import before_access, seams
from common_024 import read, sha
from compose_review_050 import norm
from peer_origin_061 import digest, need
from phase_erc import trunk_claims
from power_face import undo_power_face
from usb_review_046 import pin_xy


def stages(src, d, root):
    s = src["solution"]
    initial = src["initial"]["solution"]
    board = d["board"]
    b = initial["board"]
    log = s["append"]
    req = src["request"]["board"]
    parts = {p["id"]: p for p in b["parts"]}
    declared = {p["id"]: norm(p) for p in req["parts"]}
    need(len(declared) == len(req["parts"]) == len(parts) == len(b["parts"])
         and declared == {name: norm({k: p[k] for k in ("id","mpn","package","bind")})
                          for name,p in parts.items()}
         and all(b[k] == v for k,v in req.items() if k not in ("rules","parts"))
         and {"power","width_um","routing_keepout"} <= set(req["rules"])
         and all(b["rules"][k] == v for k,v in req["rules"].items()),
         "request parts, stencil or rules changed at placement")
    access, audit = s["dft"], src["initial"]["audit"]
    need(src["audit"] is src["copper"] is access["board"] is access["routes"] is None
         and access["qualified"] is access["measured"] is audit["qualified"] is False
         and initial["qualified"] is initial["measured"] is False
         and access["status"] == "geometry_pass" and audit["ok"] is True and not audit["open"],
         "stale geometry or unsupported release claim")
    need(b == src["placement"]["board"] == src["route_request"]["board"] == dict(board, probes=[])
         and initial["key"] == s["dft"]["base_key"] == src["placement"]["key"]
         and initial["ok"] is src["initial"]["audit"]["power_paths"]["ok"] is True
         and not initial["open"] and not s["open"] and d["routes"] == s["routes"]
         and s["dft"]["contacts"] == d["contacts"] and d["required_access"] == s["dft"]["nets"]
         and s["dft"]["fixture"] == d["fixture"] and not b["locked"],
         "pre-probe board or endpoints")
    original = initial["routes"]
    first = {r["net"]: deepcopy(r) for r in original}
    widths = b["rules"]["width_um"]
    need(len(first) == len(original) and set(first) == set(d["schematic"]["nets"])
         and log["before_sha256"] == digest(original), "base copper")
    allowed = {(a,z) for a,z,_,_ in src["bypass"]}
    poses = pin_xy(b)
    nets = {pin: net for net, pins in d["schematic"]["nets"].items() for pin in pins}
    for edit in log["edits"]:
        n = edit["net"]
        row = first[n]
        j = len(row["lines"])
        need(edit["index"] == j and edit["layer"] == 1
             and (edit["source"],edit["target"]) in allowed
             and edit["width_um"] == b["line"] < widths[n]
             and edit["from"] != edit["to"], "auxiliary branch")
        source, target = edit["source"], edit["target"]
        x,y,l1 = poses[source]
        a,c,l2 = poses[target]
        dx,dy = a-x,c-y
        def along(pt):
            u,v = pt[0]-x,pt[1]-y
            need(u*dy == v*dx, "off-axis addition")
            return u*dx + v*dy
        need(nets[source] == nets[target] == n and l1 == l2 == 1
             and 0 <= along(edit["from"]) < along(edit["to"]) <= dx*dx+dy*dy,
             "addition outside its capacitor and regulator")
        row["lines"].append([edit["from"], edit["to"], 1])
        row.setdefault("width_um", {})[str(j)] = edit["width_um"]
    # serde_json object keys in the serialized Rust Value sort lexicographically.
    import json
    first = json.loads(json.dumps(first, sort_keys=True))
    after = [first[r["net"]] for r in original]
    trunk_claims(b, original, audit["power_paths"])
    trunk_claims(b, after, log["trunks"])
    need(log["after_sha256"] == s["surface"]["before_sha256"] == digest(after)
         and log["bypass"] == s["bypass"] and log["trunks"]["ok"] is True,
         "appended copper or power audit")
    rows = before_access(s)
    if "stock" in src:
        from inner_mesh import undo_inner_mesh
        pre = undo_inner_mesh(s, rows, root)
        from sparse_balance import undo_balance
        from power_face import undo_joints

        undo_balance(s, rows, root)
        undo_joints(s, rows, root)
        undo_power_face(s, rows, root)
    else:
        need(not {"inner_mesh", "balance", "joints"}.intersection(s), "mesh with no stack")
        pre = undo_power_face(s, rows, root)
    changed = {e["net"] for e in s["surface"]["edits"]}
    need(changed <= set(first), "unknown edited net")
    seams(dict(surface=s["surface"], before_surface=[first[n] for n in sorted(changed)]), rows, widths)
    need(list(rows.values()) == after, "unreported edits to placed routes")
    return dict(initial=log["before_sha256"], bypass=log["after_sha256"],
                before_dft=pre, return_edits=len(s["power_face"]["edits"]), final=digest(s["routes"]),
                branches=len(log["edits"]), signals=sorted(changed), probes=len(s["dft"]["added"]))


def verify_initial(src, idx):
    """Compare the original solver metric to its own, never the revised, copper."""
    from math import dist
    from compose_review_050 import top

    initial = src["initial"]
    sol, audit = initial["solution"], initial["audit"]
    b, routes = sol["board"], sol["routes"]
    layer = [0] * len(b["copper"])
    for run in routes:
        for a, z, level in run["lines"]:
            need(type(level) is int and 0 < level <= len(layer), "initial layer")
            # All squared distances are integers, hence there are no .5 ties.
            layer[level - 1] += round(dist(a, z))
    traces = {r["net"]: r for r in routes}
    need(
        len(routes) == len(traces)
        and sol["revision"] == digest([sol["key"], routes])
        and sol["geometry_drc"] is audit["geometry_drc"] is sol["erc"] is True
        and sol["stack"] == len(layer)
        and sol["layer_um"] == layer
        and sol["length_um"] == sum(layer)
        and sol["via"] == sum(len(r["vias"]) for r in routes)
        and sol["connected"] == sol["nets"] == len(routes),
        "initial route statistics",
    )
    selected = sol["selected"]
    fields = (
        "key",
        "ok",
        "stack",
        "process",
        "nets",
        "connected",
        "layer_um",
        "length_um",
        "via",
        "expanded",
        "erc",
        "geometry_drc",
        "qualified",
        "measured",
        "open",
    )
    need(
        type(selected) is int
        and 0 <= selected < len(sol["reports"])
        and all(sol["reports"][selected][k] == sol[k] for k in fields),
        "initial selected report",
    )
    diag = sol["diagnostic"]
    work = diag["work"]
    limit = b["budget"] or 20000
    cap = min(
        limit * len(routes),
        src["route_request"].get("board_limit", limit * len(routes)),
    )
    used = sum(work.values())
    need(
        diag["method"] == src["route_request"]["solver"] == "power"
        and work.keys() <= traces.keys()
        and all(type(n) is int and 0 <= n <= limit for n in work.values())
        and used == sol["expanded"]
        and used <= cap
        and used + diag["remaining"] == cap
        and diag["audit"] == audit["power_paths"]
        and initial["copper"]
        == dict(
            connected=len(routes),
            nets=len(routes),
            length_um=sum(layer),
            via=sol["via"],
            work=used,
            power_paths=True,
        ),
        "initial power summary",
    )
    # Rust finish() logs the first missing or over-length top-side path
    # before append(). Check the original endpoints and that exact revision.
    expected = []
    pos = pin_xy(b)
    nets = {pin: net for net, pins in src["schematic"]["nets"].items() for pin in pins}
    for a, z, radius, bound in src["bypass"]:
        u, v = pos[a], pos[z]
        need(
            nets[a] == nets[z] and u[2] == v[2] == 1 and dist(u[:2], v[:2]) <= radius,
            "initial bypass endpoints",
        )
        try:
            if top(traces[nets[a]], u[:2], v[:2]) <= bound:
                continue
        except ValueError as bad:
            if str(bad) != "missing explicit top path":
                raise
        expected.append(
            dict(
                stage="bypass",
                key=sol["key"],
                routes_sha256=digest(routes),
                error=f"E_CARRIER top bypass path {a} {z}",
            )
        )
        break
    need(
        idx["earlier_attempts"] == expected
        and bool(src["solution"]["append"]["edits"]) == bool(expected),
        "initial bypass history",
    )


def origin(root, idx, src, d, review, query, mutate):
    policy = Path(root) / "library/brief/screen.json"
    data = read(policy)
    frozen = read(Path(root) / "examples/acceptance/phase.json")
    del frozen["detail"]
    spec = dict(frozen, stage="route", **data["phase"])
    projection = idx["projection"]
    need(projection["measured"] is projection["qualified"] is False
         and projection["electrical_pass"] is None and projection["held"] is True,
         "electrical claim in held projection")
    need(idx["base_spec"] == idx["design_spec"] == spec
         and idx["policy_digest"] == sha(policy)
         and src["mode"] == "phase_bridge" and src["offline_only"] is True
         and src["release"] is src["ok"] is False
         and src["routed"] is src["placed"] is src["geometry_ok"] is True
         and idx["holds"] == src["holds"] and idx["evidence_gaps"] == src["holds"] + [
             "stack_and_drill_process","dc_drop_and_return","phase_terminal_access"]
         and src["status"] == "review_blocked" and review["holds"] == ["upstream"]
         and idx["power"] == review["power"] and idx["access"] == review["access"]
         and spec["ambient_c"] == query["common"]["ambient_c"] == data["ambient_c"]
         and spec["size_mm"] == query["brief"]["size_mm"]
         and src["solution"]["board"] == d["board"] and src["key"] == d["key"],
         "phase envelope, policy or engineering hold")
    if "stock" in src:
        verify_initial(src, idx)
    records = stages(src, d, root)
    rejected = []
    if mutate:
        changes = [
            ("trunk_before", ("append","before_sha256"), "0"*64),
            ("trunk_after", ("append","after_sha256"), "0"*64),
            ("signal_before", ("surface","before_sha256"), "0"*64),
            ("signal_after", ("surface","after_sha256"), "0"*64),
            ("signal_budget", ("surface","tried"), -1),
            ("access", ("dft","key"), "0"*64),
            ("return_start", ("power_face","before_sha256"), "0"*64),
            ("return_end", ("power_face","after_sha256"), "0"*64),
            ("return_tried", ("power_face","tried"), -1),
            ("dft_qualified", ("dft","qualified"), True),
            ("mixed_copper", ("dft","routes"), []),
        ]
        if records["return_edits"]:
            changes.extend([("return_gap", ("power_face","edits",0,"gap_ceil_um"), 0),
                            ("return_net", ("power_face","edits",0,"net"), "")])
        if records["branches"]:
            changes.append(("branch_width", ("append","edits",0,"width_um"), 0))
            changes.append(("branch_outside", ("append","edits",0,"from"), [-1,-1]))
        for tag, path, value in changes:
            bad = deepcopy(src)
            o = bad["solution"]
            for k in path[:-1]:
                o = o[k]
            o[path[-1]] = value
            try:
                stages(bad,d,root)
            except ValueError:
                rejected.append(tag)
            else:
                raise ValueError("accepted "+tag)
    return dict(policy=sha(policy), copper=records), rejected
