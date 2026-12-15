"""Diagnose local return entrapment from a failed placement, without changing it."""

from pathlib import Path
from collections import deque, Counter
from argparse import ArgumentParser
from copy import deepcopy
import json
from math import dist
from clock_feedback_053 import need, one, read, sha
from clock_window_053 import pin, rot, plus
from shapely import Point, LineString, box, union_all


def reach(d, c, layer, flip=False):
    bd = d["board"]
    parts = deepcopy(bd["parts"])
    origin, number = c.split(".")
    cap = one(p for p in parts if p["id"] == origin)
    ground = bd["ground"]
    need(
        cap["bind"][number] == ground and len(cap["bind"]) == 2 and not cap["bottom"],
        "bypass ground",
    )
    rail = one(n for n in cap["bind"].values() if n != ground)
    if flip:
        cap["rot"] = (cap["rot"] + 180) % 360
    seed = pin(cap, number)
    near = []
    for m, n, maxlen in bd["rules"]["near"]:
        if m.split(".")[0] != origin:
            continue
        other, k = n.split(".")
        end = one(p for p in parts if p["id"] == other)
        v = dist(pin(cap, m.split(".")[1]), pin(end, k))
        near.append(dict(link=[m, n], radius_um=maxlen, distance_um=v))
        need(v <= maxlen, "near constraint")
    gap = bd["gap"]
    step = bd["grid"]
    via = bd["through_um"][2] / 2
    route = bd["rules"]["width_um"].get(ground, bd["line"]) / 2
    limit = step * 15

    def nearby(p):
        return max(abs(a - b) for a, b in zip(p, seed)) <= limit

    objects = []
    masks = []

    def area(center, dims):
        x, y = center
        a, b = [abs(i) / 2 for i in dims]
        return box(x - a, y - b, x + a, y + b)

    def save(sh, net):
        if sh.distance(Point(seed)) <= limit * 2 and net != ground:
            objects.append(sh)

    for p in parts:
        pkg = p["package"]
        for k, _, _, _, g in pkg["sites"]:
            land = pkg["lands"][g]
            point = pin(p, k)
            if Point(point).distance(Point(seed)) > limit * 3:
                continue
            need(land["rect"], "local nonrectangular land")
            save(area(point, rot(land["size"], p["rot"])), p["bind"].get(k))
            masks.append(area(point, rot(land["mask"], p["rot"])))
    for r in d["routes"]:
        if layer == "pads":
            continue
        if layer == "feed" and r["net"] != rail:
            continue
        for i, (a, b, z) in enumerate(r["lines"]):
            if z != 1:
                continue
            nominal = bd["rules"]["width_um"].get(r["net"], bd["line"])
            w = r.get("width_um", {}).get(str(i), nominal)
            save(LineString([a, b]).buffer(w / 2, quad_segs=48), r["net"])
        for v in r["vias"]:
            save(Point(v["at"]).buffer(v["land"] / 2, quad_segs=48), r["net"])
    obs = union_all(objects)
    exposed = union_all(masks)
    seen = {seed}
    queue = deque([seed])
    rejected = Counter()
    escapes = 0
    escaped_box = False
    while queue:
        pos = queue.popleft()
        pt = Point(pos)
        if pt.distance(obs) < gap + via:
            rejected["foreign_copper"] += 1
        elif pt.distance(exposed) < 80 + via:
            rejected["mask"] += 1
        else:
            escapes += 1
        for dx in (-step, 0, step):
            for dy in (-step, 0, step):
                new = plus(pos, (dx, dy))
                if new in seen:
                    continue
                if LineString([pos, new]).distance(obs) < gap + route:
                    continue
                if not nearby(new):
                    escaped_box = True
                    continue
                queue.append(new)
                seen.add(new)
    return dict(
        rotated_180=flip,
        mask_bridge_um=80,
        copper_gap_um=gap,
        hypothesis=layer,
        proximity=near,
        reachable=len(seen),
        rejected=dict(rejected),
        potential_via_count=escapes,
        continues_outside_local_box=escaped_box,
    )


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("failed", type=Path)
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    d = read(args.failed)["placement"]
    issue = one(x for x in d["missed"] if x["net"] == d["board"]["ground"])
    item = issue["from"]
    states = [reach(d, item, key) for key in ["pads", "feed", "all"]]
    states.append(reach(d, item, "pads", True))
    out = dict(
        key=d["key"],
        input_sha256=sha(args.failed),
        failed=issue,
        cases=states,
        scope="Optimistic top-only via screen and fixed-width 8-neighbor search on original grid. Omits lower layers and does not reroute, commit or assert success of alternatives.",
    )
    with args.out.open("x", encoding="utf8", newline="\n") as f:
        json.dump(out, f, indent=2)
    print(states)
