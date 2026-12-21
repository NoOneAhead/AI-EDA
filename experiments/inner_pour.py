"""Reconstruct connected inner ground pours from the emitted routing primitives."""

from functools import lru_cache

from delivery_042 import json_hash as stamp
from peer_origin_061 import need


@lru_cache(maxsize=24)
def contacts(lines, holes, width, guard, minimum, gap):
    import shapely as sh

    # Euclidean distances on complete centrelines. This is independent of
    # the router's scan conversion, seed search and adjacency convention.
    shapes = sh.linestrings([[(x, y), (end, y)] for x, end, y in lines])
    tree = sh.STRtree(shapes)
    points = sh.points([(x, y) for x, y, _ in holes])
    joins = []
    groups = [set() for _ in lines]
    roots = [set() for _ in lines]
    first, second = tree.query(shapes, predicate="dwithin", distance=width + gap)
    for a, b in zip(first, second, strict=True):
        if a < b:
            distance = shapes[a].distance(shapes[b])
            if distance >= width + gap:
                continue
            need(distance <= width - minimum, "pour neck")
            joins.append((int(a), int(b), None))
            groups[a].add(b)
            groups[b].add(a)
    bars, members = tree.query(
        points, predicate="dwithin", distance=(width + max(v[2] for v in holes)) / 2 + gap
    )
    for a, i in zip(bars, members, strict=True):
        x, y, land = holes[a]
        d = shapes[i].distance(points[a])
        if d < (land + width) / 2 + gap:
            need(d <= width / 2 - guard, "pour barrel contact")
            joins.append((int(i), None, (x, y)))
            roots[i].add((x, y))
    todo, count, all_pads = set(range(len(lines))), 0, set()
    while todo:
        walk = [todo.pop()]
        pads = set()
        while walk:
            i = walk.pop()
            pads.update(roots[i])
            new = todo & groups[i]
            todo.difference_update(new)
            walk.extend(new)
        need(len(pads) >= 2, "pour floating or single via")
        all_pads.update(pads)
        count += 1
    return count, tuple(sorted(all_pads)), tuple(joins)


def undo(board, diag, rows, *, joins=None):
    rule = board["rules"]
    pitch = rule.get("ground_pour_pitch_um")
    log = diag.get("inner_pour")
    if pitch is None and log is None:
        return None
    from pathlib import Path
    import readback_034 as rb

    w = rule.get("ground_fill_width_um")
    width, gap = board["line"], board["gap"]
    ground = board["ground"]
    need(
        isinstance(log, dict)
        and log["status"] == "geometry_only"
        and log["qualified"] is False
        and log["reason"] is None
        and log["net"] == ground
        and board["process"] == "ML"
        and type(pitch) is type(w) is int
        and 100 <= pitch <= 1600
        and width <= w <= 1600
        and not w % 2
        and (w - width) ** 2 >= 2 * pitch**2
        and 2 * pitch >= w + gap
        and ground in board["planes"].values()
        and ground not in board["locked"]
        and log["after_sha256"] == stamp(rows)
        and log["settings"]
        == dict(
            extra_drill_clearance_um=109,
            minimum_barrels=2,
            pitch_um=pitch,
            segments_per_layer=8192,
            width_um=w,
        ),
        "pour policy",
    )
    guard = 2 * rb.reference(Path("library/hdi/index.json"))["entries"]["ML"]["etch"]
    (target,) = [run for run in rows if run["net"] == ground]
    lines = target["lines"]
    holes = tuple(
        sorted(
            (*v["at"], v["land"])
            for v in target["vias"]
            if v["first"] == 1
            and v["last"] == len(board["copper"])
            and not v["nfp"]
            and v["drill"] == "through"
            and not v["vip"]
        )
    )
    levels = [i for i in range(2, len(board["copper"])) if str(i) not in board["planes"]]
    ox = rule.get("edge_um", 300) + w // 2
    need(len(set(holes)) == len(holes) >= 2 and len(levels) == len(log["layers"]) > 0, "pour scope")
    stop = len(lines)
    for level, block in zip(reversed(levels), reversed(log["layers"]), strict=True):
        a, n = block["start"], block["count"]
        need(
            type(a) is type(n) is int
            and 0 <= a < stop
            and stop - a == n <= 8192
            and block["layer"] == level
            and stamp(lines[a:stop]) == block["append_sha256"],
            "pour span",
        )
        order = []
        for (x, y), (end, z), layer in lines[a:stop]:
            need(
                all(type(v) is int for v in (x, y, end, z, layer))
                and layer == level
                and x < end
                and z == y
                and all((v - ox) % pitch == 0 for v in (x, y, end)),
                "pour grid",
            )
            order.append((x, end, y))
        need(
            len(set(order)) == n and order == sorted(order, key=lambda a: (a[0], a[2], a[1])),
            "pour stroke order",
        )
        count, anchors, touching = contacts(tuple(order), holes, w, guard, width, gap)
        if joins is not None:
            for i, j, centre in touching:
                other = centre if j is None else lines[a + j][0]
                joins.append((ground, (*lines[a + i][0], level), (*other, level)))
        need(
            type(block["components"]) is int
            and block["components"] == count
            and block["anchors_um"] == list(map(list, anchors)),
            "pour anchors",
        )
        stop = a
    balance = diag.get("balance", {})
    start = balance.get("start", stop)
    back = {}
    for action in balance.get("bridges", []):
        size = action.get("width_um", w)
        need(type(size) is int and size % 2 == 0 and max(pitch, width) <= size <= w, "return width")
        for _ in action["points"][1:]:
            back[str(start + len(back))] = size
    need(
        type(start) is int
        and 0 <= start <= stop
        and len(lines) - stop <= 16384
        and len(back) == stop - start
        and target.get("width_um") == back | {str(i): w for i in range(stop, len(lines))}
        and all(l in (1, len(board["copper"])) for _, _, l in lines[:stop]),
        "pour widths",
    )
    del lines[stop:]
    if start == stop:
        del target["width_um"]
    else:
        target["width_um"] = back
    need(stamp(rows) == log["before_sha256"], "pour baseline")
    return [
        dict(layer=a["layer"], components=a["components"], strokes=a["count"], anchors=len(a["anchors_um"]))
        for a in log["layers"]
    ]
