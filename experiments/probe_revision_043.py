"""Audit dedicated contact revisions on a rectangular, through-via ML23 design.
The pre-contact solution and post-contact geometry are independently bound where
both exist. This module does not control a fixture or claim physical access.
"""

from copy import deepcopy
from itertools import combinations
from math import dist, hypot
from delivery_042 import require, match, unique, absolute, AuditError
from copper_graph_042 import copper_graph


def point_rect(p, center, wh, pad=0):
    return hypot(
        *(
            max(0, abs(a - c) - w / 2 - pad)
            for a, c, w in zip(p, center, wh, strict=True)
        )
    )


def occupied(a, b, p):
    x, y = p
    return (
        (x - a[0]) * (b[1] - a[1]) == (y - a[1]) * (b[0] - a[0])
        and min(a[0], b[0]) <= x <= max(a[0], b[0])
        and min(a[1], b[1]) <= y <= max(a[1], b[1])
    )


def trace_extra(before, after):
    match(after["base_key"], before["key"], "BASE", "solution")
    one, two = before["board"].copy(), after["board"].copy()
    old, added = one.pop("probes"), two.pop("probes")
    match(two, one, "REVISION", "immutable board")
    changes = unique((x["net"], x) for x in after["added"])
    match(sorted(added), sorted(old + list(changes)), "ADDED", "probe inventory")
    require(not set(old) & set(changes), "OVERWRITE", "existing contact")
    initial = deepcopy(unique((r["net"], r) for r in before["routes"]))
    for name, x in changes.items():
        require(name in initial and name not in one.get("locked", []), "LOCKED", name)
        run = initial[name]
        require(not run.get("probe"), "OVERWRITE", name)
        run["probe"] = [x["at"], x["layer"]]
        if x["at"] != x["from"]:
            run["lines"].append([x["from"], x["at"], x["layer"]])
    match(
        unique((r["net"], r) for r in after["routes"]), initial, "TRACE_EDIT", "routes"
    )
    return "PASS"


def terminal_graph(state, parts, library):
    b = state["board"]
    n = len(b["copper"])
    require(
        n in (2, 4)
        and b["process"] == "ML23"
        and not b.get("npth")
        and not b.get("mounts"),
        "MODEL",
        "ML23",
        "UNSUPPORTED",
    )
    bodies = []
    pads = []
    required = set(b["planes"].values()) | {b["ground"]}
    for item in b["parts"]:
        name = item["id"]
        p = parts[name]
        placement = p["placement"]
        pkg = item.get("package") or library[item["mpn"]]
        side = n if item["bottom"] else 1
        match(
            (placement["at_um"], placement["face"], placement["angle"]),
            (item["at"], "B" if item["bottom"] else "T", item["rot"]),
            "POSE",
            name,
        )
        at, wh = absolute(placement, pkg.get("body_offset") or [0, 0], pkg["body"])
        bodies.append((side, at, wh, pkg["court"] + pkg["tolerance"], name))
        for label, _, role, _, _ in pkg["sites"]:
            pin = p["pins"][label]
            land = pin["land"]
            require(land["rect"], "RECT", name, "UNSUPPORTED")
            if role in ("source", "power", "ground") and pin["net"]:
                required.add(pin["net"])
            wh = land["mask"][::-1] if item["rot"] % 180 else land["mask"]
            pads.append(
                (
                    side,
                    pin["at_um"],
                    [max(a, c) for a, c in zip(wh, pin["size_um"], strict=True)],
                    pin["net"],
                    name + "." + label,
                )
            )
    return required, bodies, pads


def check(state, metadata, parts, library, extra=()):
    b = state["board"]
    n = len(b["copper"])
    require(
        metadata["qualified"] is False
        and metadata["measured"] is False
        and metadata["ok"] is True
        and not metadata["open"]
        and not metadata["missing"]
        and metadata["status"] == "geometry_pass",
        "CLAIM",
        "access",
    )
    match(metadata["key"], state["key"], "KEY", "access")
    required, bodies, pads = terminal_graph(state, parts, library)
    expected = required | set(extra)
    match(
        sorted(metadata["nets"]),
        sorted(expected),
        "TARGETS",
        "source, power, return and requested",
    )
    runs = unique((x["net"], x) for x in state["routes"])
    probes = {k: r["probe"] for k, r in runs.items() if r.get("probe")}
    match(sorted(probes), sorted(b["probes"]), "PROBE_SET", "route labels")
    require(expected <= probes.keys(), "MISSING", "probe", "UNSUPPORTED")
    contacts = unique((x["net"], x) for x in metadata["contacts"])
    match(set(contacts), expected, "CONTACT_SET", "rails")
    vias = [v for r in runs.values() for v in r["vias"]]
    changes = unique((x["net"], x) for x in metadata["added"])
    match(
        set(changes),
        set(metadata["before_missing"]),
        "NEW_CONTACT",
        "previously missing",
    )
    require(set(changes) <= expected, "TARGETS", "addition")
    # ML23 nominal copper D500 and mask D560. Etch 1 um radial, registration 20 um.
    f = metadata["fixture"]
    tip, error, shaft, pitch, edge = [
        f[key]
        for key in (
            "tip_um",
            "position_um",
            "keepout_radius_um",
            "min_pitch_um",
            "edge_um",
        )
    ]
    require(
        all(type(v) is int for v in (tip, error, shaft, pitch, edge))
        and 250 <= tip <= 5000
        and tip % 2 == 0
        and 60 <= error <= 1500
        and max(tip / 2 + error, 750) <= shaft <= 10000
        and max(1500, shaft) <= edge <= 50000
        and 2 * shaft <= pitch <= 50000
        and f["face"] in ("top", "bottom", "both"),
        "POLICY",
        "fixture",
    )
    margin = min(250 - 1, 280 - 20) - tip / 2 - error
    require(margin >= 0, "TIP", "copper or opening")
    audit = []
    for name, (p, side) in probes.items():
        require(
            side in (1, n) and f["face"] in ("both", "top" if side == 1 else "bottom"),
            "FACE",
            name,
        )
        edge_margin = (
            min(min(x, w - x) for x, w in zip(p, b["size"], strict=True)) - edge
        )
        require(edge_margin >= 0, "EDGE", name)
        if name in contacts:
            contact = contacts[name]
            match(
                [
                    contact[k]
                    for k in (
                        "at",
                        "layer",
                        "contact",
                        "copper_um",
                        "opening_um",
                        "margin_um",
                    )
                ],
                [p, side, "probe", 500, 560, margin],
                "CONTACT",
                name,
            )
        for layer, center, wh, *_ in f["no_access"] + b.get("rules", {}).get(
            "no_body", []
        ):
            require(
                layer != side or point_rect(p, center, wh) > shaft, "EXCLUSION", name
            )
        clear = [
            (point_rect(p, at, wh, z) - shaft, ref)
            for face, at, wh, z, ref in bodies
            if face == side
        ]
        clear += [
            (point_rect(p, at, wh) - shaft, ref)
            for face, at, wh, _, ref in pads
            if face == side
        ]
        for v in vias:
            d = dist(v["at"], p)
            require(d > tip / 2 + error + v["land"] / 2, "VIA_LAND", name)
            clear.append((d - shaft - v["tool"] / 2 - 20, "via " + str(v["at"])))
        closest = min(clear, default=(None, None))
        require(closest[0] is None or closest[0] >= 0, "SHAFT", name)
        if name in changes:
            x = changes[name]
            a = x["from"]
            match((x["at"], x["layer"]), (p, side), "ADD_CONTACT", name)
            span = dist(a, p)
            require(
                (a[0] == p[0] or a[1] == p[1])
                and span == x["added_um"]
                and span <= 6000
                and span % 250 == 0,
                "SPUR_LENGTH",
                name,
            )
            run = runs[name]
            lines = run["lines"]
            if span:
                require(lines and lines[-1] == [a, p, side], "NEW_SPUR", name)
                lines = lines[:-1]
            anchored = (
                any(
                    layer == side and net == name and a == at
                    for layer, at, _, net, _ in pads
                )
                or any(v["at"] == a for v in run["vias"])
                or any(side == layer and occupied(u, v, a) for u, v, layer in lines)
            )
            require(anchored, "ANCHOR", name)
        audit.append(
            dict(
                net=name,
                at=p,
                layer=side,
                edge_margin_um=edge_margin,
                shaft_margin_um=closest[0],
                closest=closest[1],
            )
        )
    for (x, (p, first)), (y, (q, second)) in combinations(probes.items(), 2):
        require(
            dist(p, q) >= (pitch if first == second else 900), "SPACING", x + "/" + y
        )
    return dict(
        status="PASS",
        required=sorted(required),
        contacts=audit,
        fixture=f,
        tip_margin_um=margin,
        added_length_um=sum(x["added_um"] for x in changes.values()),
        measured=False,
        scope="Dry nominal XY. ML23, through vias, rectangular SMD and dedicated probes only. No Z, force, mechanical fixture, registration calibration or contact qualification.",
    )


def audit(state, parts, library, before=None, metadata=None, extra=()):
    info = state if metadata is None else metadata
    result = check(state, info, parts, library, extra)
    result["retention"] = (
        trace_extra(before, state) if before is not None else "UNKNOWN"
    )
    if before is not None:
        result["copper"] = copper_graph(state["board"], state["routes"], parts)
    defects = {}

    def reject(label, fn):
        try:
            fn()
        except AuditError as e:
            defects[label] = e.code
            return
        raise RuntimeError("unexpected contact pass: " + label)

    for label in ("contact", "tip", "excluded", "coverage", "measured", "margin"):
        clone = deepcopy(info)
        p = clone["contacts"][0]
        if label == "contact":
            p["at"][0] += 1
        elif label == "tip":
            clone["fixture"]["tip_um"] = 500
        elif label == "excluded":
            clone["fixture"]["no_access"].append([p["layer"], p["at"], [1000, 1000]])
        elif label == "coverage":
            clone["nets"].pop()
        elif label == "measured":
            clone["measured"] = True
        elif label == "margin":
            p["margin_um"] += 1
        reject(label, lambda: check(state, clone, parts, library, extra))
    if info["added"]:
        clone = deepcopy(info)
        clone["added"][0]["added_um"] += 100
        reject("spur", lambda: check(state, clone, parts, library, extra))
    if before is not None:
        for label in ("base", "pose", "old_route"):
            altered = deepcopy(state)
            if label == "base":
                altered["base_key"] = "stale"
            elif label == "pose":
                altered["board"]["parts"][0]["at"][0] += 100
            elif label == "old_route":
                r = next(x for x in altered["routes"] if x["lines"])
                r["lines"][0][0][0] += 10
            reject(label, lambda: trace_extra(before, altered))
    result["faults"] = defects
    return result
