"""Audit the routing edits. Fields and fabrication gap checks are separate."""

from copy import deepcopy
from math import dist
from itertools import pairwise
import re

from interface_erc_062 import dft_edits, replay_bridges
from peer_origin_061 import digest
from usb_parts_032 import require
from usb_review_046 import pin_xy


def length(lines):
    return sum(round(dist(a, b)) for a, b, _ in lines)


def leaves(s, vin, pins, rules):
    edits = s.get("bypass_edits", [])
    if not edits:
        require(
            not any(k in s for k in ("before_bypass_vin", "before_bypass_sha256")), "missing bypass edits"
        )
        return
    previous = deepcopy(s["before_bypass_vin"])
    allowed = {(a, b) for a, b, *_ in rules}
    for edit in edits:
        a, b = edit["source"], edit["target"]
        path, old = edit["path"], edit["removed"]
        require(
            (a, b) in allowed
            and len(old) >= 2
            and len(path) >= 2
            and edit["tried"] > 0
            and list(pins[a]) == path[0] + [1] == old[0] + [1]
            and list(pins[b]) == path[-1] + [1],
            "bypass endpoint",
        )
        allowed.remove((a, b))
        for x, y in pairwise(old):
            hits = [t for t in previous["lines"] if t[2] == 1 and x in t[:2]]
            require(len(hits) == 1 and x != y and y in hits[0][:2], "shared or foreign bypass leaf")
            previous["lines"].remove(hits[0])
        exits = [v for v in previous["vias"] if v["at"] == old[-1]]
        require(
            len(exits) == 1
            and not any(old[-1] in t[:2] for t in previous["lines"])
            and (exits[0]["first"], exits[0]["last"]) == (1, 4),
            "shared or absent bypass via",
        )
        previous["vias"].remove(exits[0])
        lines = [[x, y, 1] for x, y in pairwise(path)]
        require(edit["length_um"] == length(lines), "bypass stroke length")
        previous["lines"].extend(lines)
    require(previous == vin, "bypass changed unrelated copper")


def bend_counts(dft, rows):
    """Necessary counting bounds for a complete two-pass search, not a reroute."""
    stage = dft.get("bend_search")
    require(isinstance(stage, dict)
            and all(type(x) is int for x in (dft["checks"], dft["budget"], stage["checks"],
                                              stage["step_um"], stage["max_length_um"]))
            and stage["step_um"] == 250 and stage["max_length_um"] == 8000
            and 0 <= stage["checks"] <= dft["checks"] <= dft["budget"] <= 120000
            and dft["budget"] > 0, "missing bend search or invalid budget")
    skipped = stage.get("pruned_by_prefix", 0)
    require(type(skipped) is int and ("pruned_by_prefix" not in stage or skipped > 0),
            "invalid pruned prefix count")
    charged = stage["checks"]
    bent = [a for a in dft["added"] if "bend" in a]
    straight_hits = len(dft["added"]) - len(bent)
    # A bent net first exhausted 97 straight offsets at every anchor. Each
    # anchor then has 8 sign/order choices for every split of 2..32 steps.
    available = (dft["checks"] - charged - straight_hits) // 97
    seeds = visits = paid = 0
    for a in bent:
        # The surviving first leg may have been trimmed. All strictly
        # shorter total offsets had to be enumerated before this success.
        k = a["added_um"] // 250
        longest = max((max(abs(u[0] - v[0]), abs(u[1] - v[1]))
                       for u, v, layer in rows[a["net"]]["lines"] if layer == a["layer"]),
                      default=0)
        n = min(8192, 1 + (longest + 249) // 250)
        seeds += n
        visits += n * 4 * (k - 1) * (k - 2) + 1
        # No prefix can clip another distinct seed on the first offset.
        paid += 1 + (n if k > 2 else 0)
    require(bool(bent) == bool(charged + skipped) and available >= seeds
            and charged >= paid and visits <= charged + skipped <= available * 3968,
            "inconsistent straight and bent probe accounting")


def before_access(s, *, bends=False):
    """Undo only probe stubs, then independently rebuild their physical path."""
    b = s["board"]
    dft = s["dft"]
    routes = s["routes"]
    rows = {r["net"]: deepcopy(r) for r in routes}
    require(
        len(rows) == len(routes)
        and sorted(a["net"] for a in dft["added"]) == sorted(b["probes"])
        and dft["key"] == s["key"]
        and dft["ok"] and not dft["missing"] and not dft["open"]
        and 0 <= dft["checks"] <= dft["budget"] <= 120000,
        "access revision or budget",
    )
    for a in dft["added"]:
        row = rows[a["net"]]
        n = 2 if "bend" in a else int(a["from"] != a["at"])
        require(len(row["lines"]) >= n and row["probe"] == [a["at"], a["layer"]],
                "probe length or layer")
        row["probe"] = None
        if n:
            del row["lines"][-n:]
    dft_edits(dict(solution=dict(routes=list(rows.values()))),
              dict(added=dft["added"], routes=routes), layers=len(b["copper"]), bends=bends)
    if bends:
        bend_counts(dft, rows)
    return rows


def seams(s, rows, widths, *, allow_reanchor=False):
    log = s["surface"]
    original = {r["net"]: r for r in s["before_surface"]}
    touched = {x["net"] for x in log["edits"]}
    require(
        len(original) == len(s["before_surface"])
        and set(original) == touched
        and touched <= set(rows) - set(widths)
        # Planar removals precede repair_selected and do not use its counter.
        and type(log["tried"]) is int
        and sum(e["kind"] != "planar" for e in log["edits"]) <= log["tried"] <= 1024,
        "protected seam edit",
    )
    for n, r in original.items():
        edits = [e for e in log["edits"] if e["net"] == n]
        post = rows[n]
        require(
            all(t["before"] > t["after"] >= 0 for t in edits)
            and all(a["after"] == b["before"] for a, b in pairwise(edits))
            and length(post["lines"]) - length(r["lines"]) == sum(t["delta_um"] for t in edits)
            and r["probe"] is post["probe"] is None
            and not r.get("width_um"),
            "seam delta",
        )
        if edits[0]["kind"] == "planar":
            require(
                len(edits) == 1
                and edits[0]["removed_vias"] == len(r["vias"]) > 0
                and edits[0]["delta_um"] < 0
                and not edits[0]["after"]
                and not post["vias"]
                and all(layer == 1 for _, _, layer in post["lines"]),
                "planar replacement",
            )
        elif allow_reanchor and edits[-1]["kind"].startswith("Reanchor("):
            require(
                re.fullmatch(r"Reanchor\(Trace\(\d+\),Trace\(\d+\)\)", edits[-1]["kind"])
                and edits[-1]["after"] == 0
                and all(re.fullmatch(r"(?:Hole|Trace)\(\d+\)", e["kind"]) for e in edits[:-1])
                and [dict(v, at=None) for v in r["vias"]] == [dict(v, at=None) for v in post["vias"]]
                and (len(edits) > 1 or r["vias"] == post["vias"]),
                "unverified signal re-anchor",
            )
        else:
            require(
                all(re.fullmatch(r"(?:Hole|Trace)\(\d+\)", t["kind"]) for t in edits)
                and [dict(v, at=None) for v in r["vias"]] == [dict(v, at=None) for v in post["vias"]],
                "signal via or edit type",
            )
        if edits[0]["kind"] != "planar":
            # A regular seam edit can only move the via identified by Hole(i).
            # A trace edit may change the later line numbering, never the vias.
            holes = {int(t["kind"][5:-1]) for t in edits if t["kind"].startswith("Hole(")}
            moved = {i for i,(a,z) in enumerate(zip(r["vias"],post["vias"])) if a["at"] != z["at"]}
            require(moved <= holes and all(i < len(r["vias"]) for i in holes), "signal via index")
    require(log["after_sha256"] == digest(list(rows.values())), "post-seam copper")
    rows.update(original)
    require(log["before_sha256"] == digest(list(rows.values())), "pre-seam copper")


def replay(s, d):
    b = d["board"]
    placed = s["placement"]["board"]
    dft = s["dft"]
    rows = {r["net"]: deepcopy(r) for r in s["routes"]}
    require(
        placed == dict(b, probes=[])
        and not placed["locked"]
        and len(rows) == len(s["routes"])
        and set(rows) == set(d["schematic"]["nets"])
        and dft["key"] == d["key"]
        and dft["nets"] == d["required_access"]
        and sorted(a["net"] for a in dft["added"]) == sorted(b["probes"]),
        "DFT inventory",
    )
    for a in dft["added"]:
        row = rows[a["net"]]
        row["probe"] = None
        if a["from"] != a["at"]:
            row["lines"].pop()
    routes = list(rows.values())
    dft_edits(dict(solution=dict(routes=routes)), dict(added=dft["added"], routes=s["routes"]))
    log = s["ground_bridge"]
    g = b["ground"]
    require(log["after_sha256"] == digest(routes), "DFT changed bridge history")
    bridge = None
    if log["changed"] is True:
        width = log["width_um"]
        require(
            log["board"] == dft["base_key"]
            and log["net"] == g
            and log["layer"] == 4
            and b["rules"]["width_um"][g] <= width <= b["rules"]["power"]["spread_max_um"] <= 1600
            and width % 2 == 0,
            "bridge authority",
        )
        n = sum(len(v["points"]) - 1 for v in log["bridges"])
        before = deepcopy(rows[g])
        require(0 < n <= len(before["lines"]), "bridge count")
        del before["lines"][-n:]
        before.pop("width_um", None)
        rows[g] = before
        bridge = replay_bridges(list(rows.values()), routes, log)
    else:
        require(log["changed"] is False and not log.get("bridges"), "unrecorded bridge")
    require(
        log["before_sha256"] == digest(list(rows.values()))
        and not any(r.get("width_um") for r in rows.values()),
        "unrelated power width or stale bridge prefix",
    )
    seams(s, rows, b["rules"]["width_um"])
    leaves(s, rows["VIN"], pin_xy(b), d["bypass"])
    if "before_bypass_vin" in s:
        rows["VIN"] = s["before_bypass_vin"]
        require(s["before_bypass_sha256"] == digest(list(rows.values())), "unrelated original route")
    return dict(
        initial=digest(list(rows.values())),
        bypass=s["surface"]["before_sha256"],
        surface=log["before_sha256"],
        bridge=bridge,
        probes=len(dft["added"]),
        final=digest(s["routes"]),
    )


def trunks(src, d):
    b = d["board"]
    rules = b["rules"]
    power = rules["power"]
    report = src["solution"]["trunks"]
    rows = {r["net"]: r for r in d["routes"]}
    nets = {"VIN", "GND"} | {tag + r["id"] for tag in ("OUT", "SW") for r in src["electrical"]["branches"]}
    require(
        report["ok"] is True
        and report["neck_max_um"] == power["neck_max_um"] == 0
        and len(nets) == len(report["paths"]) == len(power["paths"])
        and {r["net"] for r in report["paths"]} == {r["net"] for r in power["paths"]} == nets
        and set(rules["width_um"]) == nets
        and src["length_um"] == sum(length(r["lines"]) for r in rows.values())
        and src["vias"] == sum(len(r["vias"]) for r in rows.values()),
        "power trunk summary",
    )
    for p in report["paths"]:
        net = p["net"]
        row = rows[net]
        cmd = next(x for x in power["paths"] if x["net"] == net)
        require(
            p["width_um"] == rules["width_um"][net] >= 500
            and not p["necks"]
            and p["max_neck_um"] == p["subwidth_length_um"] == 0
            and p["routed_vias"] == len(row["vias"])
            and p["required_parallel_vias"] == cmd["vias"] == 1
            and sorted(p["terminals"]) == sorted(cmd["terminals"]) == sorted(d["schematic"]["nets"][net])
            and abs(sum(dist(a, c) for a, c, _ in row["lines"]) - p["full_length_um"]) < 1e-6,
            "trunk " + net,
        )
