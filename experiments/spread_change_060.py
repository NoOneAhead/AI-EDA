"""Read-only witnesses for pressure-triggered, top-side copper edits.
Independent of Rust path reports. Reject unsupported paths and unproven stops.
"""

from collections import defaultdict
from copy import deepcopy
from itertools import combinations
from math import dist, floor, ceil
import shapely as sh
from fit_fab_057 import digest, marks, lines
from mcu_fab_052 import primitive, flash
from thermal_corner_053 import bind

SLOT_SCOPE = "Same-net surface shortest-join screen, pre-drill Shape geometry only. No closed cavity, etch, mask, CAM or ordering proof."
EPS = 1e-7


def need(ok, msg):
    if not ok:
        raise ValueError("E_SPREAD_CHANGE " + msg)


def same(a, b):
    return digest(a) == digest(b)


def metal(query):
    b = query["board"]
    need(
        len(b["copper"]) == 4 and not b.get("npth") and not b["rules"].get("exclusion"),
        "unsupported copper stack",
    )
    by = defaultdict(list)
    pads, _, _, nets, *_ = marks(query)
    for k, r in pads.items():
        by[nets[k], 1].append(primitive(r))
    for command, layer, n in lines(query):
        if layer in (1, 4):
            by[n, layer].append(primitive(command))
    for r in query["routes"]:
        if r.get("probe"):
            p, layer = r["probe"]
            by[r["net"], layer].append(primitive(flash(tuple(p), 500)))
        for via in r["vias"]:
            need(
                via["drill"] == "through"
                and not via["nfp"]
                and via["first"] == 1
                and via["last"] == 4,
                "unsupported via",
            )
            for layer in (1, 4):
                by[r["net"], layer].append(
                    primitive(flash(tuple(via["at"]), via["land"]))
                )
    return by


def strip(a, ra, b, rb, others):
    # Convex hull of all tied nearest chords. Require the actual copper of the
    # *other* shapes to cover the entire hull. Rounded contours are inscribed.
    delta = a.distance(b)
    points = []
    for g, h, r in ((a, b, ra), (b, a, rb)):
        for vertex in sh.get_coordinates(g):
            p = sh.Point(vertex)
            if abs(p.distance(h) - delta) > EPS:
                continue
            x, y = sh.shortest_line(p, h).coords
            for f in (r / delta, 1 - (ra + rb - r) / delta):
                points.append([i + (j - i) * f for i, j in zip(x, y, strict=True)])
    need(points, "no closest chord")
    hull = sh.MultiPoint(points).convex_hull
    masks = [c for c in others if c.intersects(hull)]
    need(
        masks and sh.union_all(masks).buffer(EPS).covers(hull), "uncovered same-net gap"
    )
    # Only certify a single native visit when a convex witness covers the
    # whole strip. A chain or subdivision needs an independent witness too.
    need(any(c.buffer(EPS).covers(hull) for c in masks), "unsupported split strip")


def slots(query, changed):
    by = metal(query)
    pairs = clips = 0
    for (net, _), items in by.items():
        if net not in changed:
            continue
        n = len(items)
        pairs += n * (n - 1) // 2
        need(pairs <= 200000, "pair budget")
        shapes = [g.buffer(r, quad_segs=96) if r else g for g, r in items]
        for i, j in combinations(range(n), 2):
            a, x = items[i]
            b, y = items[j]
            gap = a.distance(b) - x - y
            if EPS < gap < query["board"]["gap"] - EPS:
                clips += 2 * (n - 2)
                need(clips <= 2000000, "clip budget")
                strip(a, x, b, y, [g for k, g in enumerate(shapes) if k not in (i, j)])
    return dict(
        admissible=True,
        qualified=False,
        nets=sorted(changed),
        gap_um=query["board"]["gap"],
        issues=[],
        pairs=pairs,
        primitive_clips=clips,
        scope=SLOT_SCOPE,
    )


def width(b, r, i):
    return r.get("width_um", {}).get(
        str(i), b["rules"]["width_um"].get(r["net"], b["line"])
    )


def replace(r, edits):
    out = deepcopy(r)
    out["lines"] = []
    widths = {}
    for i, edge in enumerate(r["lines"]):
        if i in edits:
            need(edge[2] == 1, "buried trace")
            for p, q, w in edits[i]:
                need(
                    p != q and type(w) is int and w > 0 and w % 2 == 0, "illegal stroke"
                )
                widths[str(len(out["lines"]))] = w
                out["lines"].append([list(p), list(q), 1])
        else:
            if str(i) in r.get("width_um", {}):
                widths[str(len(out["lines"]))] = r["width_um"][str(i)]
            out["lines"].append(edge)
    out["width_um"] = widths
    return out


def geometry(query):
    b = query["board"]
    pads, _, _, nets, *_ = marks(query)
    xy = {k: r[4] for k, r in pads.items()}
    roles = {
        p["id"] + "." + s[0]: s[2] for p in b["parts"] for s in p["package"]["sites"]
    }
    runs = {r["net"]: r for r in query["routes"]}
    need(len(runs) == len(query["routes"]), "duplicate net")
    watts = {k: v for k, v in query["conditions"]["watts"].items() if v > 0}
    return b, xy, nets, pads, roles, runs, watts


def unlocked(b, net):
    return (
        net in b["rules"]["width_um"]
        and net not in b["locked"]
        and all(net not in row[:2] for row in b["pairs"])
        and all(net not in row["nets"] for row in b.get("coupled", []))
    )


def mates(b, p):
    return {z if p == a else a for a, z, _ in b["rules"]["near"] if p in (a, z)}


def tied_input(r, start, end, xy, nets, b):
    stops = {p for k, p in xy.items() if nets[k] == r["net"] and p != start}
    stops.update(tuple(v["at"]) for v in r["vias"])
    if r.get("probe"):
        stops.add(tuple(r["probe"][0]))
    adj = defaultdict(list)
    for i, (x, y, layer) in enumerate(r["lines"]):
        if layer == 1:
            adj[tuple(x)].append((i, tuple(y)))
            adj[tuple(y)].append((i, tuple(x)))
    need(
        start not in stops and len(adj[start]) == 1 and len(adj[end]) >= 2,
        "tied input degree",
    )
    chain = []
    at = start
    while at != end:
        options = [v for v in adj[at] if v[0] not in {x[0] for x in chain}]
        need(len(options) == 1 and at not in stops and len(chain) < 32, "shared input")
        i, z = options[0]
        span = sh.LineString([at, z])
        need(
            not any(span.contains(sh.Point(t)) for t in stops | set(adj)),
            "interior tap",
        )
        chain.append((i, at, z, width(b, r, i)))
        at = z
    need(len(chain) >= 3, "unsupported tail")
    return chain


def elbow(doc, query, hot):
    b, xy, nets, pads, roles, runs, watts = geometry(query)
    planes = set(b["planes"].values())
    hits = [
        k
        for k in watts
        if nets[k] in planes and primitive(pads[k])[0].covers(sh.Point(hot))
    ]
    if not hits:
        return None, "no heated plane land"
    need(len(hits) == 1 and unlocked(b, nets[hits[0]]), "plane selection")
    center = hits[0]
    g = xy[center]
    arm = runs[nets[center]]
    vias = {tuple(v["at"]) for v in arm["vias"]}
    links = []
    for i, (p, z, layer) in enumerate(arm["lines"]):
        if layer == 1 and g in (tuple(p), tuple(z)):
            other = tuple(z) if tuple(p) == g else tuple(p)
            if other in vias:
                links.append((i, other))
    need(len(links) == 1, "plane via")
    feed, via = links[0]
    along = int(g[0] == via[0])
    cross = 1 - along
    need(via[cross] == g[cross] and via[along] != g[along], "via axis")

    def pt(x, y):
        return (y, x) if along else (x, y)

    protected = set(watts)
    for u, v, *_ in doc["bypass"]:
        protected.update([u, v])
    for load in query["conditions"]["loads"]:
        protected.update(load["source"] + load["sink"])
    owner = center.rsplit(".", 1)[0]
    adjacent = [
        k
        for k, x in xy.items()
        if k.rsplit(".", 1)[0] == owner
        and nets[k] != nets[center]
        and x[along] == g[along]
    ]
    choices = []
    for main in adjacent:
        if main not in watts or roles[main] != "power" or not unlocked(b, nets[main]):
            continue
        side = xy[main][cross] - g[cross]
        ties = [
            k
            for k in adjacent
            if roles[k] == "input"
            and nets[k] == nets[main]
            and k not in protected
            and (xy[k][cross] - g[cross]) * side < 0
        ]
        if len(ties) != 1:
            continue
        for cap in mates(b, main):
            if (
                nets[cap] == nets[main]
                and xy[cap][cross] == xy[main][cross]
                and cap.rsplit(".", 1)[0] != owner
            ):
                choices.append((-watts[main], main, cap, ties[0]))
    need(choices, "no verified supply")
    _, main, cap, tied = min(choices)
    r = runs[nets[main]]
    peak = b["rules"]["power"]["spread_max_um"]
    need(
        type(peak) is int
        and 0 < peak <= 10000
        and peak % 2 == 0
        and all(pads[k][1] == "rect" for k in (main, tied)),
        "invalid elbow limits",
    )
    grid = b["grid"]
    head = xy[main]
    toe = xy[cap]
    lead_room = min(abs(g[cross] - xy[k][cross]) - b["gap"] for k in (main, tied))
    half = min(
        peak // 2,
        *(
            abs(g[cross] - xy[k][cross]) - b["gap"] - pads[k][2 + cross] // 2
            for k in (main, tied)
        ),
    )
    lead = min(peak, 2 * (lead_room - half))
    space = abs(head[along] - toe[along])
    n = min((space - 1) // (2 * grid), max(1, ceil((peak - lead) / (2 * grid))))
    need(
        1 <= n <= 6
        and 2 * half >= width(b, arm, feed)
        and lead >= b["rules"]["width_um"][r["net"]],
        "bend room",
    )
    excursion = n * grid
    middle = min(peak, lead + 2 * excursion)
    toward = 1 if head[along] > toe[along] else -1
    out = 1 if head[cross] > g[cross] else -1
    a = pt(toe[along] + toward * excursion, toe[cross] + out * excursion)
    z = pt(head[along] - toward * excursion, head[cross] + out * excursion)
    line = [
        i
        for i, (p, q, level) in enumerate(r["lines"])
        if level == 1 and {tuple(p), tuple(q)} == {head, toe}
    ]
    need(len(line) == 1, "straight bypass")
    trail = tied_input(r, xy[tied], head, xy, nets, b)
    tail = [(p, q, w) for _, p, q, w in trail]
    u, v, w = tail[-2]
    _, t, h = tail[-1]
    d = abs(t[cross] - u[cross])
    need(
        u[cross] == v[cross]
        and (v[along] - u[along]) * toward > 0
        and (t[along] - v[along]) * toward == d > 0,
        "corner",
    )
    corner = pt(u[along] + toward * d, t[cross])
    tail[0] = (tail[0][0], tail[0][1], lead)
    tail[-2:] = [(u, corner, h), (corner, t, w)]
    edits = {i: [] for i, *_ in trail}
    edits[trail[0][0]] = tail
    need(line[0] not in edits, "input crosses bypass")
    edits[line[0]] = [(toe, a, lead), (a, z, middle), (z, head, lead)]
    shoulder = 2 * grid
    need(abs(g[along] - via[along]) > shoulder, "short shoulder")
    join = pt(
        via[along] + (shoulder if g[along] > via[along] else -shoulder), via[cross]
    )
    finish = sh.LineString([join, via])
    end = min(
        peak,
        2
        * (
            floor(min(primitive(pads[k])[0].distance(finish) for k in (main, tied)))
            - b["gap"]
        ),
    )
    need(end > 2 * half, "insufficient shoulder")
    revised = deepcopy(arm)
    revised["lines"][feed] = [list(g), list(join), 1]
    widths = revised.setdefault("width_um", {})
    widths[str(feed)] = 2 * half
    widths[str(len(arm["lines"]))] = end
    revised["lines"].append([list(join), list(via), 1])
    note = dict(
        operation="exchange_corner",
        plane=center,
        supply=main,
        tied=tied,
        bypass=cap,
        excursion_um=excursion,
        plane_width_um=2 * half,
        lead_um=lead,
        middle_um=middle,
        shoulder_um=shoulder,
        end_um=end,
    )
    return ({r["net"]: replace(r, edits), arm["net"]: revised}, note), None


def branch(r, b, xy, nets, land, cap, along, limit):
    # Graphs are topologically traversed from the actual pad centre. A
    # via, probe or another same-net terminal ends the eligible prefix.
    start, end = xy[land], xy[cap]
    cross = 1 - along
    direction = 1 if end[cross] > start[cross] else -1
    taps = {p for k, p in xy.items() if k != land and nets[k] == r["net"]}
    taps.update(tuple(v["at"]) for v in r["vias"])
    if r.get("probe") and r["probe"][1] == 1:
        taps.add(tuple(r["probe"][0]))
    adj = defaultdict(list)
    for i, (p, z, layer) in enumerate(r["lines"]):
        if layer == 1:
            adj[tuple(p)].append((i, tuple(z)))
            adj[tuple(z)].append((i, tuple(p)))
    chain = []
    at = start
    while len(chain) < 64:
        out = [(i, t) for i, t in adj[at] if not chain or i != chain[-1][0]]
        choices = [
            (i, t)
            for i, t in out
            if t[along] == at[along]
            and direction * (t[cross] - at[cross]) > 0
            and direction * (end[cross] - t[cross]) >= 0
        ]
        need(len(choices) <= 1, "ambiguous continuation")
        if not choices or (chain and len(out) != 1):
            break
        i, z = choices[0]
        seg = sh.LineString([at, z])
        if any(seg.covers(sh.Point(p)) for p in taps):
            break
        need(not any(seg.contains(sh.Point(p)) for p in adj), "interior connection")
        chain.append((i, z, width(b, r, i)))
        if chain[-1][2] == limit and dist(start, z) >= limit:
            break
        at = z
    need(len(chain) >= 2 and chain[-1][2] == limit, "trunk width")
    return chain


def jog(start, along, offset, chain):
    if not offset:
        return [start] + [z for _, z, _ in chain]
    cross = 1 - along
    end = chain[-1][1]
    dx = end[cross] - start[cross]
    need(abs(dx) > 2 * abs(offset), "return length")
    direction = 1 if dx > 0 else -1

    def shifted(p):
        t = list(p)
        t[along] += offset
        return tuple(t)

    back = list(shifted(end))
    back[cross] -= direction * abs(offset)
    return (
        [start, shifted(start)]
        + [shifted(z) for _, z, _ in chain if direction * (back[cross] - z[cross]) > 0]
        + [tuple(back), end]
    )


def widths(query, net, chain, path, limit):
    # Direct distance bounds rather than a second binary search. For
    # separated same-net shapes first contact is *excluded*, even at a tangent.
    b = query["board"]
    rules = b["rules"]
    r = next(x for x in query["routes"] if x["net"] == net)
    prior = [(sh.LineString(r["lines"][i][:2]), w / 2) for i, _, w in chain]

    def gap(n):
        return rules["clearance"].get(n, b["gap"])

    obstacles = []
    for (other, layer), items in metal(query).items():
        if layer != 1:
            continue
        for g, rad in items:
            if other != net:
                obstacles.append((g, rad + max(gap(other), gap(net)), False))
            elif all(line.distance(g) > rad + half + EPS for line, half in prior):
                obstacles.append((g, rad, True))
    result = []
    for a, z in zip(path, path[1:]):
        line = sh.LineString([a, z])
        edge = (
            min(
                min(x, size - x)
                for p in (a, z)
                for x, size in zip(p, b["size"], strict=True)
            )
            - rules["edge_um"]
        )
        half = min(limit // 2, edge)
        for g, rad, strict in obstacles:
            d = line.distance(g) - rad
            half = min(half, ceil(d - EPS) - 1 if strict else floor(d + EPS))
        need(2 * half >= rules["width_um"][net], "width blocked")
        result.append(2 * half)
    return result


def length(r):
    return sum(floor(dist(p, z) + 0.5) for p, z, _ in r["lines"])


def foot(query, hot, steps):
    b, xy, nets, pads, roles, runs, watts = geometry(query)
    pitch = query["conditions"]["pitch_um"]
    hits = [
        k
        for k in watts
        if pads[k][1] == "rect"
        and all(
            2 * abs(x - y) < pitch + d
            for x, y, d in zip(xy[k], hot, pads[k][2:4], strict=True)
        )
    ]
    if not hits:
        return None, "E_HEAT no loaded land"
    if (
        len(hits) != 1
        or nets[hits[0]] not in b["planes"].values()
        or not unlocked(b, nets[hits[0]])
    ):
        return None, "foot ambiguous or protected supply"
    land = hits[0]
    size = pads[land][2:4]
    along = int(size[1] > size[0])
    p = xy[land]
    offset = steps * b["grid"] * ((hot[along] > p[along]) - (hot[along] < p[along]))
    if (
        size[0] == size[1]
        or abs(offset) >= size[along] // 2
        or abs(offset) != steps * b["grid"]
    ):
        return None, "foot outside land"
    choices = [
        (dist(p, xy[k]), k)
        for k in mates(b, land)
        if nets[k] == nets[land]
        and roles[k] == "passive"
        and xy[k] != p
        and xy[k][along] == p[along]
    ]
    if not choices:
        return None, "E_HEAT no perpendicular bypass"
    _, cap = min(choices)
    limit = b["rules"]["power"]["spread_max_um"]
    need(type(limit) is int and 2 <= limit <= 1600, "width limit")
    net = nets[land]
    r = runs[net]
    chain = branch(r, b, xy, nets, land, cap, along, limit)
    path = jog(p, along, offset, chain)
    values = widths(query, net, chain, path, limit)
    if offset:
        edits = {i: [] for i, _, _ in chain}
        edits[chain[0][0]] = list(zip(path[:-1], path[1:], values, strict=True))
        updated = replace(r, edits)
    else:
        updated = deepcopy(r)
        for (i, _, w), new in zip(chain, values, strict=True):
            if new > w:
                updated.setdefault("width_um", {})[str(i)] = new
        if same(r, updated):
            return None, "foot no wider section"
    note = dict(
        net=net,
        land=land,
        bypass=cap,
        hot=hot,
        pitch_um=pitch,
        steps=steps,
        offset_um=offset,
        watts=float(watts[land]),
        original=[(i, w) for i, _, w in chain],
        path=path,
        width_um=values,
        length_change_um=length(updated) - length(r),
        status="geometry_only",
        qualified=False,
        adopted=False,
    )
    return ({net: updated}, note), None


def verify(doc, query, step):
    """Compare a triggered step with fresh geometry, metadata and net order.
    The caller checks the full pressure suite, scheduled pitch, thermal result,
    termination policy, connectivity, CAM and current-path order separately.
    """
    b = query["board"]
    c = query["conditions"]
    basis, sep, tag = c["basis"].rpartition(" | request-sha256=")
    need(
        query["op"] == "rail_audit"
        and query["detail"] is True
        and sep
        and tag
        and same(bind(dict(query, conditions=dict(c, basis=basis))), query),
        "request seal",
    )
    need(
        same(b, doc["board"])
        and c["heat_model"] == "slices"
        and type(c["plane_refinement"]) is int
        and c["plane_refinement"] == 1,
        "board or thermal model",
    )
    need(
        all(type(w) in (int, float) and w >= 0 for w in c["watts"].values()),
        "source power",
    )
    runs = query["routes"]
    before = digest(runs)
    pitch = c["pitch_um"]
    hot, layer, _ = step["hotspot"]
    need(
        before == step["copper"]
        and type(pitch) is type(step["pitch_um"]) is int
        and 100 <= pitch == step["pitch_um"] <= 1500
        and type(layer) is int
        and layer == 1,
        "copper or pitch",
    )
    need(
        len(hot) == 2
        and all(
            type(x) is int
            and 0 <= x < size
            and size % pitch == 0
            and x % pitch == pitch // 2
            for x, size in zip(hot, b["size"], strict=True)
        ),
        "hotspot grid",
    )
    attempts = step["attempts"]
    need(type(attempts) is list and 1 <= len(attempts) <= 4, "attempt count")
    for i, record in enumerate(attempts):
        need(
            type(record) is dict
            and type(record.get("option")) is int
            and record["option"] == i
            and record["before"] == before,
            "attempt order",
        )
        edit, reason = (
            elbow(doc, query, hot) if i == 0 else foot(query, hot, (0, 2, 3)[i - 1])
        )
        base = dict(option=i, before=before)
        if reason is not None:
            need(same(record, dict(base, rejected=reason)), "rejection evidence")
            continue
        need(i + 1 == len(attempts), "continued after valid edit")
        changes, note = edit
        next_runs = [changes.get(r["net"], r) for r in runs]
        changed = [
            new for new, old in zip(next_runs, runs, strict=True) if not same(old, new)
        ]
        need(
            set(changes) == {r["net"] for r in changed} and changed,
            "no physical change",
        )
        need(
            same(note, record.get("change")) and same(changed, record.get("changed")),
            "edit geometry or metadata",
        )
        proof = slots(dict(query, routes=next_runs), changes)
        expected = dict(
            base, after=digest(next_runs), change=note, changed=changed, slots=proof
        )
        need(same(expected, record), "route seal or slot evidence")
        return
    need(len(attempts) == 4, "incomplete search")
