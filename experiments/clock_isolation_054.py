"""Replay an MCU shunt isolation proposal from the frozen package and compact whole-net replacements.

No native process, CAD engine, prior placement coordinates or board-specific component references.
"""

from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
from itertools import product
from math import dist, floor, isclose
from pathlib import Path
import json

from shapely import box, union_all
from clock_copper_053 import artwork, shape, project, trans, CAPS
from clock_feedback_053 import need, one, read, packet, wire
from clock_si_053.replay import core
from stack_parts_051 import deck_key, verified


def digest(x):
    return sha256(
        json.dumps(
            x,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        ).encode()
    ).hexdigest()


def circle(x, w, y=None, clear=False):
    return clear, ("C", w, w), tuple(x), tuple(y) if y is not None else None


def marks(d):
    b = d["board"]
    top = {}
    cuts = []
    pads = {}
    for p in b["parts"]:
        need(not p["bottom"], "requires top parts")
        for pin, _, role, loc, g in p["package"]["sites"]:
            if role == "missing":
                continue
            land = p["package"]["lands"][g]
            n = p["bind"].get(pin, "!" + p["id"] + "." + pin)
            a, h = land["size"]
            if p["rot"] % 180:
                a, h = h, a
            tool = ("R" if land["rect"] else "C", a, h)
            pos = trans(p, *loc)
            m = False, tool, pos, None
            pads[p["id"] + "." + pin] = (n, m)
            top.setdefault(n, []).append(m)
            if land.get("pth_um") and n != b["ground"]:
                need(a == h and tool[0] == "C", "PTH shape")
                cuts.append(circle(pos, a + 2 * b["gap"], clear=True))
    seen = set()
    for t in d["routes"]:
        name = t["net"]
        need(name not in seen, "duplicate route")
        seen.add(name)
        dest = top[name]
        w = b["rules"]["width_um"].get(name, b["line"])
        for j, (p, q, layer) in enumerate(t["lines"]):
            need(layer in (1, len(b["copper"])) and p != q, "unsupported track")
            if layer == 1:
                dest.append(circle(p, t.get("width_um", {}).get(str(j), w), q))
        for v in t["vias"]:
            need(
                v["first"] == 1 and v["last"] == len(b["copper"]) and not v["nfp"],
                "via stack",
            )
            dest.append(circle(v["at"], v["land"]))
            if name != b["ground"]:
                cuts.append(circle(v["at"], v["anti"], clear=True))
        if t["probe"] and t["probe"][1] == 1:
            contact = one(
                c
                for c in d["contacts"]
                if c["net"] == name and c["at"] == t["probe"][0]
            )
            dest.append(circle(t["probe"][0], contact["copper_um"]))
    need(seen == set(d["schematic"]["nets"]), "net set")
    return top, cuts, pads


def flatten(x):
    return [a for k in x.values() for a in k]


@lru_cache(maxsize=4096)
def cached(x):
    return core(x)


def sep(m, n):
    a, r = cached(m)
    b, s = cached(n)
    return a.distance(b) - r - s


def closest(ms, ns):
    return min(((sep(x, y), x, y) for x, y in product(ms, ns)), key=lambda t: t[0])


def copper(m, n=48):
    return union_all([shape(x, n) for x in m])


def part(d, id):
    return one(x for x in d["board"]["parts"] if x["id"] == id)


def route(d, n):
    return one(x for x in d["routes"] if x["net"] == n)


def pad(p, n):
    key = one(k for k, v in p["bind"].items() if v == n)
    pin = one(z for z in p["package"]["sites"] if z[0] == key)
    return list(trans(p, *pin[3]))


def body(p, extra=0):
    a, b = p["package"]["body"]
    if p["rot"] % 180:
        a, b = b, a
    x, y = p["at"]
    e = p["package"]["court"] + p["package"]["tolerance"] + extra
    return box(x - a / 2 - e, y - b / 2 - e, x + a / 2 + e, y + b / 2 + e)


def tail(lines, start, end):
    here = start
    taken = []
    while here != end:
        i, nxt = one(
            (i, (b if a == here else a))
            for i, (a, b, z) in enumerate(lines)
            if i not in taken and z == 1 and here in [a, b]
        )
        taken.append(i)
        here = nxt
    return taken


def profile(d, scope, net):
    b = d["board"]
    g = b["ground"]
    k = d["timing"]["conditions"]["refs"][scope["hse"].index(net)]
    c = part(d, k)
    p, q, limit = one(
        (p, q, k0) for p, q, k0 in b["rules"]["near"] if p.split(".")[0] == k
    )
    signal, earth = pad(c, net), pad(c, g)
    target = pad(part(d, q.split(".")[0]), net)
    nr = route(d, net)
    need(not nr.get("width_um") and not nr["vias"], "HSE leaf unsupported")
    cut = tail(nr["lines"], signal, target)
    ground = route(d, g)
    i = one(
        i
        for i, (a, z, layer) in enumerate(ground["lines"])
        if layer == 1 and earth in (a, z)
    )
    hole = one(a for a in ground["lines"][i][:2] if a != earth)
    j = one(i for i, v in enumerate(ground["vias"]) if v["at"] == hole)
    need(
        not any(hole in row[:2] for h, row in enumerate(ground["lines"]) if h != i),
        "non-leaf return via, rerun before balance",
    )
    return dict(
        cap=k,
        net=net,
        ground=g,
        leaf=cut,
        ground_line=i,
        ground_via=j,
        old_hole=hole,
        before=c["at"],
        rot=c["rot"],
        signal=signal,
        earth=earth,
        target=target,
        near_um=limit,
    )


def proposal(d, cfg, pos, rot):
    v = deepcopy(d)
    c = part(v, cfg["cap"])
    c.update(at=list(pos), rot=rot)
    signal = pad(c, cfg["net"])
    earth = pad(c, cfg["ground"])
    offset = [x - y for x, y in zip(cfg["old_hole"], cfg["earth"])]
    via = list(trans(dict(at=earth, rot=rot - cfg["rot"]), *offset))
    nr = route(v, cfg["net"])
    nr["lines"] = [z for i, z in enumerate(nr["lines"]) if i not in cfg["leaf"]] + [
        [signal, cfg["target"], 1]
    ]
    gr = route(v, cfg["ground"])
    gr["lines"][cfg["ground_line"]] = [earth, via, 1]
    gr["vias"][cfg["ground_via"]]["at"] = via
    return v


def localcheck(d, v, profile, scope, extra):
    b = v["board"]
    c = part(v, profile["cap"])
    g, n = profile["ground"], profile["net"]
    sr = route(v, n)["lines"][-1]
    need(
        sr[0] == pad(c, n)
        and sr[1] == profile["target"]
        and 0 < dist(*sr[:2]) <= profile["near_um"],
        "near",
    )
    need(sr[0][0] == sr[1][0] or sr[0][1] == sr[1][1], "axis")
    near_body = body(c)
    need(
        min(near_body.distance(body(p)) for p in b["parts"] if p["id"] != c["id"]) > 0,
        "body",
    )
    gr = route(v, g)
    via = gr["vias"][profile["ground_via"]]
    end = via["at"]
    need(gr["lines"][profile["ground_line"]] == [pad(c, g), end, 1], "ground")
    prior = marks(d)[0]
    top, void, pads = marks(v)
    critical = {}
    # L1 exact separations of all changed features against every other top conductor.
    for k in [n, g]:
        added = list((Counter(top[k]) - Counter(prior[k])).elements())
        others = flatten({name: ms for name, ms in top.items() if name != k})
        critical[k] = closest(added, others)[0]
        need(critical[k] >= b["gap"], "foreign trace")
    need(closest(top[n], top[scope["rail"]])[0] >= b["gap"] + extra, "pressure")
    need(closest(top[n], void)[0] >= 0, "projection")
    need(copper(top[n]).geom_type == "Polygon", "open")
    hole_shape = circle(end, via["land"])
    need(
        closest([hole_shape], [m for _, m in pads.values()])[0] >= b["gap"],
        "via against pad",
    )
    need(
        closest(
            [hole_shape],
            [
                circle(x["at"], x["land"])
                for r in v["routes"]
                for x in r["vias"]
                if x is not via
            ],
        )[0]
        >= b["gap"],
        "via against via",
    )
    need(
        all(
            b["rules"]["edge_um"] + via["land"] / 2
            <= x
            <= size - b["rules"]["edge_um"] - via["land"] / 2
            for x, size in zip(end, b["size"])
        ),
        "via edge",
    )
    for r in v["routes"]:
        name = r["net"]
        if name == g:
            continue
        w = b["rules"]["width_um"].get(name, b["line"])
        for j, (p, q, z) in enumerate(r["lines"]):
            if z == 1:
                continue
            thick = r.get("width_um", {}).get(str(j), w)
            need(sep(hole_shape, circle(p, thick, q)) >= b["gap"], "backside")
    return dict(
        at=c["at"],
        rot=c["rot"],
        leg_um=dist(*sr[:2]),
        via=end,
        critical_um=critical,
        rail_um=closest(top[n], top[scope["rail"]])[0],
        minimum_void_um=closest(top[n], void)[0],
        body_clearance_um=min(
            body(c).distance(body(p)) for p in b["parts"] if p["id"] != c["id"]
        ),
    )


def search(d, scope, net, extra):
    cfg = profile(d, scope, net)
    b = d["board"]
    c = part(d, cfg["cap"])
    counts = Counter()
    found = []
    selected = None
    best = None
    fixed = [body(p) for p in b["parts"] if p is not c]
    for rot in range(0, 360, 90):
        zero = dict(c, rot=rot, at=[0, 0])
        offset = pad(zero, net)
        need(sum(int(x == 0) for x in offset) == 1, "orthogonal electrode")
        direction = [(int(x < 0) - int(x > 0)) for x in offset]
        for r in range(
            b["grid"], int(cfg["near_um"] + dist((0, 0), offset)) + 1, b["grid"]
        ):
            pos = [x + r * y for x, y in zip(cfg["target"], direction)]
            q = dict(zero, at=pos)
            if r <= dist((0, 0), offset) or any(body(q).intersects(h) for h in fixed):
                counts["body"] += 1
                continue
            v = proposal(d, cfg, pos, rot)
            try:
                w = localcheck(d, v, cfg, scope, extra)
            except ValueError as e:
                counts[str(e)] += 1
                continue
            rank = (w["leg_um"], -w["rail_um"], dist(c["at"], pos), rot)
            found.append(w)
            if not best or rank < best:
                selected = v, w
                best = rank
    return cfg, counts, found, selected


def exposure(d, nets):
    b = d["board"]
    need(b["planes"]["2"] == b["ground"], "L2 ground")
    m, cuts, _ = marks(d)
    rails = [p["net"] for p in b["rules"]["power"]["paths"] if p["net"] != b["ground"]]

    def gap(n):
        return b["rules"]["clearance"].get(n, b["gap"])

    for n in nets:
        r = route(d, n)
        need(
            not r["vias"] and not r["probe"] and all(z[2] == 1 for z in r["lines"]),
            "top clock only",
        )

        def pressure(rail):
            g = closest(m[n], m[rail])[0]
            required = max(gap(n), gap(rail)) + b["gap"]
            return dict(
                net=n,
                power=rail,
                gap_um=g,
                required_um=required,
                pressure_margin_um=g - required,
                reference_gap_um=closest(m[n], cuts)[0] if cuts else None,
            )

        yield min(map(pressure, rails), key=lambda x: x["pressure_margin_um"])


def exposure_check(expected, actual):
    for left, right in zip(expected, actual, strict=True):
        need(set(left) == set(right), "isolation metrics")
        for k, v in left.items():
            ok = (
                (
                    type(right[k]) in (float, int)
                    and isclose(v, right[k], rel_tol=1e-12, abs_tol=1e-7)
                )
                if isinstance(v, float)
                else right[k] == v
            )
            need(ok, "distance " + k)


def restore(final, tr):
    before = {r["net"]: r for r in final}
    need(len(before) == len(final), "duplicate final net")
    changed = tr["restore"]
    names = {x["net"] for x in changed}
    need(
        len(changed) == len(names) > 0 and names <= before.keys(),
        "nonunique or foreign restore",
    )
    if len(changed) != len(final):
        need(all(x != before[x["net"]] for x in changed), "unchanged net in patch")
    before.update({x["net"]: x for x in changed})
    result = list(before.values())
    need(digest(result) == tr["routes_before_sha256"], "pre-isolation routes")
    return result


def original_board(d, first, tr):
    b = deepcopy(d["board"])
    p = part(dict(board=b), tr["part"])
    need(tr["to"] == [p["at"], p["rot"]] and tr["from"] != tr["to"], "placement")
    p["at"], p["rot"] = tr["from"]
    need(
        deck_key(b) == first["after"] == tr["parent"], "fitted but not yet moved board"
    )
    library = verified(Path("library/mcu_carrier/parts.json"))["parts"]
    base = deepcopy(b)
    need(
        set(first["from"]) == set(first["to"])
        and {p["id"]: p["mpn"] for p in b["parts"]} == first["to"],
        "pre/post references",
    )
    for q in base["parts"]:
        old = first["from"][q["id"]]
        if q["mpn"] != old:
            q["mpn"] = old
            q["package"]["source"]["ref"] = library[old]["source"]
    need(deck_key(base) == first["before"], "initial unfitted deck")
    return b


def check_load(d, nets, selection):
    top, _, _ = marks(d)
    h = d["laminate"]["face_um"]
    anchor = d["timing"]["conditions"]["anchor"]
    er = d["laminate"]["face_er"]
    shifts = [
        8.8541878128e-6
        * er
        * copper(top[n], 192).area
        * (1 / h - 1 / anchor["dielectric_um"])
        for n in nets
    ]
    nominal, tol = CAPS[selection["mpn"]]

    def pf(x):
        return anchor["stray_pf"] + 1 / sum(1 / (x + z) for z in shifts)

    actual = [
        pf(nominal),
        *[pf(nominal * (1 + s * tol) * (1 + s * 0.0015)) for s in (-1, 1)],
    ]
    need(
        all(
            abs(x - y) < 1e-6
            for x, y in zip(
                actual, [selection["load_pf"], *selection["corner_pf"]], strict=True
            )
        ),
        "clock capacitor model",
    )
    return actual


def length(run):
    return sum(floor(dist(p, q) + 0.5) for p, q, _ in run["lines"])


def trace_check(d, tr):
    first = d["clock_placement_before_reroute"]
    change = d["clock_change"]
    b = d["board"]
    t = d["timing"]
    need(
        tr["qualified"] is tr["measured"] is False
        and d["key"]
        == d["base_key"]
        == deck_key(b)
        == tr["key"]
        == t["parent"]
        == t["candidate_key"]
        == change["after"]
        and change["to"] == d["schematic"]["bom"] == first["to"]
        and all(change[k] == first[k] for k in ("before", "from", "old"))
        and t["changed"] is False
        and change["new"] == t["selected"] == t["current"]
        and t["routes_sha256"] == digest(d["routes"]),
        "final identities and BOM",
    )
    nets = t["copper"]["nets"]
    refs = t["conditions"]["refs"]
    n = tr["net"]
    need(
        len(nets) == len(set(nets)) == len(refs) == len(set(refs)) == 2
        and refs[nets.index(n)] == tr["part"]
        and n not in b["locked"]
        and b["ground"] not in b["locked"]
        and tr["part"] not in b["rules"]["fixed"],
        "clock ownership or locks",
    )
    before = dict(
        d, board=original_board(d, first, tr), routes=restore(d["routes"], tr)
    )
    scope = dict(hse=nets, rail=b["planes"]["3"])
    cfg = profile(before, scope, n)
    need(tr["old_via"] == cfg["old_hole"], "ground escape input")
    v = proposal(before, cfg, *tr["to"])
    need(
        v["board"] == b and digest(v["routes"]) == tr["routes_sha256"],
        "post-isolation copper",
    )
    need(
        route(v, n) == route(d, n)
        and tr["delta_um"] == length(route(v, n)) - length(route(before, n)),
        "signal length or change after isolation",
    )
    need(all(route(v, k) == route(d, k) for k in nets), "post-isolation clock changed")
    need(
        tr["new_via"] == route(v, b["ground"])["vias"][cfg["ground_via"]]["at"]
        and sum(x["at"] == tr["new_via"] for x in route(d, b["ground"])["vias"]) == 1,
        "ground escape output",
    )
    old = list(exposure(before, nets))
    new = list(exposure(v, nets))
    final = list(exposure(d, nets))
    exposure_check(old, tr["before"])
    exposure_check(new, tr["after"])
    need(
        [x["net"] for x in old if x["pressure_margin_um"] < 0] == [n],
        "unnecessary relocation",
    )
    need(
        all(x["pressure_margin_um"] >= 0 for x in new + final),
        "power clearance regression",
    )
    need(
        all(
            x["reference_gap_um"] is None or x["reference_gap_um"] >= 0
            for x in old + new + final
        ),
        "clock reference void",
    )
    pre_clock = check_load(before, nets, first["old"])
    post_clock = check_load(before, nets, first["new"])
    fit = check_load(d, nets, change["new"])
    extra = b["gap"]
    _, _, poses, best = search(before, scope, n, extra)
    need(
        best is not None and best[0]["board"] == b and best[0]["routes"] == v["routes"],
        "axis search outcome",
    )
    p = part(d, tr["part"])
    shift = round(dist(cfg["target"], p["at"]))
    off = round(dist(p["at"], pad(p, n)))
    need(
        tr["tried"] == 4 * (shift // b["grid"] - off // b["grid"])
        and 0 <= sum(tr["rejected"].values()) < tr["tried"],
        "search census",
    )
    temp = max(t["conditions"]["ambient_c"])
    return dict(
        net=n,
        shunt=tr["part"],
        initial_key=first["before"],
        fitted_key=first["after"],
        key=tr["key"],
        routes_before=tr["routes_before_sha256"],
        routes_isolated=tr["routes_sha256"],
        routes_final=digest(d["routes"]),
        eligible_geometry=len(poses),
        geometry=best[1],
        before=old,
        after=new,
        final=final,
        delta_um=tr["delta_um"],
        delta_ohm=wire(v, n, temp) - wire(before, n, temp),
        copper_c=temp,
        pf_nominal_low_high=dict(initial=pre_clock, fitted=post_clock, final=fit),
        restored_nets=[r["net"] for r in tr["restore"]],
        qualified=False,
        measured=False,
        scope="Clock placement and nominal copper clearance replay. No guarantee of load capacitance, startup, reset, service rate or immunity.",
    )


def trace_width(b, r, i):
    return r.get("width_um", {}).get(
        str(i), b["rules"]["width_um"].get(r["net"], b["line"])
    )


def offset_action(board, r, step):
    """Translate the middle of one octilinear, cap both ends, carry local width."""
    i = step["edge"]
    side = step["axis"]
    shift = step["offset_um"]
    need(
        type(i) is int
        and 0 <= i < len(r["lines"])
        and type(side) is int
        and side in (0, 1)
        and type(shift) is int
        and 0 < shift <= 500
        and shift % max(board["grid"] // 5, 1) == 0,
        "pocket index or move",
    )
    a, z, layer = r["lines"][i]
    w = trace_width(board, r, i)
    need(
        layer == step["layer"]
        and layer in (1, len(board["copper"]))
        and w == step["width_um"],
        "pocket layer or width",
    )
    k = r["net"]
    need(
        step["net"] == k
        and k not in board["locked"]
        and all(k not in p[:2] for p in board["pairs"])
        and all(k not in p["nets"] for p in board.get("coupled", [])),
        "frozen pocket",
    )
    dx, dy = z[0] - a[0], z[1] - a[1]
    need((dx or dy) and (not dx or not dy or abs(dx) == abs(dy)), "pocket trace axis")

    def interior(p):
        u, v = p[0] - a[0], p[1] - a[1]
        return u * dy == v * dx and 0 < u * dx + v * dy < dx * dx + dy * dy

    taps = [v["at"] for v in r["vias"]]
    if r["probe"]:
        taps.append(r["probe"][0])
    for p in board["parts"]:
        taps.extend(
            trans(p, *loc)
            for pin, _, _, loc, _ in p["package"]["sites"]
            if p["bind"].get(pin) == k
        )
    for j, (x, y, m) in enumerate(r["lines"]):
        if i != j and m == layer:
            need([x, y] not in ([a, z], [z, a]), "overlapping pocket segment")
            taps.extend([x, y])
    need(not any(interior(p) for p in taps), "non-leaf pocket edit")
    sx = shift * ((dx > 0) - (dx < 0))
    sy = shift * ((dy > 0) - (dy < 0))
    if sx and sy:
        need(shift < abs(dx), "pocket diagonal span")
        u = [a[0] + (0 if side else sx), a[1] + (sy if side else 0)]
        v = [z[0] - (sx if side else 0), z[1] - (0 if side else sy)]
    else:
        need(2 * shift < abs(dx) + abs(dy), "pocket axial span")
        nx, ny = (sy, -sx) if side else (-sy, sx)
        u = [a[0] + sx + nx, a[1] + sy + ny]
        v = [z[0] - sx + nx, z[1] - sy + ny]
    need(step["path"] == [a, u, v, z], "pocket coordinates")
    prior = length(r)
    r["lines"][i] = [a, u, layer]
    for x, y in [(u, v), (v, z)]:
        if str(i) in r.get("width_um", {}):
            r["width_um"][str(len(r["lines"]))] = w
        r["lines"].append([x, y, layer])
    need(length(r) - prior == step["added_length_um"], "pocket delta length")


def replay_surface(v, surface):
    board = v["board"]
    initial = surface["initial"]
    actions = surface["actions"]
    expected = "candidate_requires_cold_review" if actions else "baseline_retained"
    need(
        surface["before_sha256"] == digest(v["routes"])
        and surface["resolved"] is True
        and surface["reason"] is None
        and surface["changed"] is bool(actions)
        and surface["status"] == expected
        and bool(initial) == bool(actions)
        and len(actions) <= min(8, len(initial)),
        "pocket state",
    )
    out = dict(v, routes=deepcopy(v["routes"]))
    for defect in initial:
        r = route(v, defect["net"])

        def segment(i, r=r, layer=defect["layer"]):
            need(type(i) is int and 0 <= i < len(r["lines"]), "pocket seed index")
            a, z, lvl = r["lines"][i]
            need(lvl == layer, "pocket seed layer")
            return circle(a, trace_width(board, r, i), z)

        i, j = defect["edges"]
        g = sep(segment(i), segment(j))
        need(
            i < j
            and 0 < g < 127
            and isclose(g, defect["gap_um"], rel_tol=1e-11, abs_tol=1e-8),
            "pocket gap",
        )
    for move in actions:
        need(
            any(
                m["net"] == move["net"]
                and m["layer"] == move["layer"]
                and move["edge"] in m["edges"]
                for m in initial
            ),
            "unknown surface target",
        )
        offset_action(board, route(out, move["net"]), move)
    need(digest(out["routes"]) == surface["route_sha256"], "pocket output digest")
    return out


def surface_control(v, surface):
    tests = {
        "start_hash": "before_sha256",
        "output_hash": "route_sha256",
        "applied": "changed",
        "solved": "resolved",
    }
    rejected = []

    def reject(name, w):
        try:
            replay_surface(v, w)
        except ValueError:
            rejected.append("pocket_" + name)
        else:
            raise ValueError("accepted surface mutation " + name)

    for name, k in tests.items():
        reject(
            name,
            dict(
                surface,
                **{
                    k: False
                    if k == "resolved"
                    else not surface[k]
                    if k == "changed"
                    else ""
                },
            ),
        )
    if surface["actions"]:
        for name in [
            "layer",
            "axis",
            "width_um",
            "edge",
            "offset_um",
            "path",
            "added_length_um",
            "gap",
        ]:
            damaged = deepcopy(surface)
            a = damaged["actions"][0]
            if name == "path":
                a["path"][1][0] += 1
            elif name == "axis":
                a[name] = 1 - a[name]
            elif name == "gap":
                damaged["initial"][0]["gap_um"] += 1
            elif name == "edge":
                a[name] = -1
            else:
                a[name] += 1
            reject(name, damaged)
    return rejected


def mutations(d, tr):
    defects = []
    for tag in (
        "wrong_owner",
        "swapped_reference",
        "pre_sha",
        "post_sha",
        "different_parent",
        "missing_network",
        "duplicate_network",
        "foreign_net",
        "foreign_via",
        "changed_delta",
        "inflated_initial_pressure",
        "invented_gain",
        "physical_claim",
        "counter",
    ):
        t = deepcopy(tr)
        if tag == "wrong_owner":
            t["part"] = ""
        elif tag == "swapped_reference":
            t["to"][1] = (t["to"][1] + 180) % 360
        elif tag == "pre_sha":
            t["routes_before_sha256"] = ""
        elif tag == "post_sha":
            t["routes_sha256"] = ""
        elif tag == "different_parent":
            t["parent"] = t["key"]
        elif tag == "missing_network":
            t["restore"].pop()
        elif tag == "duplicate_network":
            t["restore"].append(t["restore"][0])
        elif tag == "foreign_net":
            t["restore"][0]["net"] = ""
        elif tag == "foreign_via":
            t["new_via"][0] += 1
        elif tag == "changed_delta":
            t["delta_um"] += 1
        elif tag == "inflated_initial_pressure":
            t["before"][0]["pressure_margin_um"] -= 1
        elif tag == "invented_gain":
            t["after"][0]["gap_um"] += 1
        elif tag == "physical_claim":
            t["measured"] = True
        elif tag == "counter":
            t["tried"] = 0
        try:
            trace_check(d, t)
        except ValueError:
            defects.append(tag)
            continue
        raise ValueError("accepted " + tag)
    return defects


def audit(package, mutate=False):
    d, proof = packet(package)
    project(d, *artwork(package))
    idx = read(package / "receipt.json")
    slot = one(
        v
        for v in idx["earlier_attempts"]
        if v["stage"] == "copper"
        and v.get("ok")
        and v["revision"] == d["key"]
        and v["clock"] == d["clock_change"]
    )
    trial = one(
        v
        for v in slot["trials"]
        if v["ok"]
        and v["key"] == d["key"]
        and v["route_sha256"] == proof["routes_sha256"]
    )
    tr = trial["reinforcement"]["isolation"]
    result = trace_check(d, tr)
    surface = trial["reinforcement"]["pockets"]
    prior = dict(
        d,
        board=original_board(d, d["clock_placement_before_reroute"], tr),
        routes=restore(d["routes"], tr),
    )
    cfg = profile(prior, dict(hse=d["timing"]["copper"]["nets"]), tr["net"])
    isolated = proposal(prior, cfg, *tr["to"])
    replayed = replay_surface(isolated, surface)
    result["surface"] = dict(
        action_count=len(surface["actions"]),
        before=digest(isolated["routes"]),
        after=digest(replayed["routes"]),
        scope="Exact copper changes only. Slit closure still needs independent final CAM.",
    )
    if mutate:
        result["rejected"] = mutations(d, tr) + surface_control(isolated, surface)
    return dict(inputs=proof, **result)


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--package", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--mutate", action="store_true")
    args = p.parse_args()
    r = audit(args.package, args.mutate)
    with args.out.open("x", encoding="utf8") as f:
        json.dump(r, f, allow_nan=False, indent=2)
        f.write("\n")
    print(r["key"], r["net"], r["delta_um"], len(r.get("rejected", [])))


if __name__ == "__main__":
    main()
