"""Replay physical endpoints of partial fanout; never count reservations as copper."""

from collections import defaultdict
from heapq import heappush, heappop
from math import ceil, hypot
from pathlib import Path
import sys

if __package__:
    from .selection import identity
    from .bank import need
else:
    from selection import identity
    from bank import need


def distances(edges, start):
    todo = [(0, start)]
    reached = {}
    while todo:
        d, node = heappop(todo)
        if node in reached:
            continue
        reached[node] = d
        for end, cost in edges[node]:
            if end not in reached:
                heappush(todo, (cost + d, end))
    return reached


def diagnostic(t, row):
    need(identity(t) == row["trial"], "trial mismatch")
    result = dict(
        status=row["status"],
        error=row.get("error"),
        repair_present="repair" in row,
        trial=row["trial"],
    )
    if "fanout" not in row:
        need(row["status"] == "REJECTED", "missing fanout")
        return result
    deck = row["placement"]["board"]
    fan = row["fanout"]
    points = {}
    for part in deck["parts"]:
        need(
            not part["bottom"] and part["rot"] in [0, 90, 180, 270],
            "unsupported orientation",
        )
        for k, _, _, (x, y), _ in part["package"]["sites"]:
            dx, dy = [(x, y), (-y, x), (-x, -y), (y, -x)][part["rot"] // 90]
            points[part["id"] + "." + k] = (part["at"][0] + dx, part["at"][1] + dy, 1)
    nets = t["schematic"]["nets"]
    by_pin = {p: n for n, ps in nets.items() for p in ps}
    runs = {r["net"]: r for r in fan["routes"]}
    need(
        len(fan["routes"]) == len(runs) == len(nets) and set(nets) == set(runs),
        "run coverage",
    )
    need(
        sum(fan["counts"].values()) == fan["expanded"] <= 350000
        and max(fan["counts"].values()) <= deck["budget"],
        "search budget",
    )
    broken = {}
    top = {}
    for net, r in runs.items():
        adj = defaultdict(list)
        links = top[net] = defaultdict(list)
        for a, b, layer in r["lines"]:
            dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
            need(
                dx + dy > 0
                and (not dx * dy or dx == dy)
                and str(layer) not in deck["planes"],
                "angle or layer",
            )
            u, v = (*a, layer), (*b, layer)
            length = ceil(hypot(dx, dy))
            adj[u].append((v, length))
            adj[v].append((u, length))
            if layer == 1:
                links[u].append((v, length))
                links[v].append((u, length))
        for hole in r["vias"]:
            need(hole["drill"] == "through" and not hole["nfp"], "unsupported barrel")
            for layer in range(hole["first"], hole["last"]):
                u, v = (*hole["at"], layer), (*hole["at"], layer + 1)
                adj[u].append((v, 0))
                adj[v].append((u, 0))
        if net in deck["planes"].values():
            # No assertion of electrical continuity inside the poured sheet.
            reachable = set()
            for hole in r["vias"]:
                reachable.update(distances(adj, (*hole["at"], 1)))
        else:
            reachable = set(distances(adj, points[nets[net][0]]))
        missing = [p for p in nets[net] if points[p] not in reachable]
        if missing:
            broken[net] = missing
    paths = []

    def local(a, b, limit, kind):
        need(by_pin[a] == by_pin[b], "mixed net")
        length = distances(top[by_pin[a]], points[a]).get(points[b])
        return dict(
            pair=[a, b],
            kind=kind,
            upper_um=length,
            limit_um=limit,
            inside=length is not None and length <= limit,
        )

    for cap in t["bypass_banks"]:
        for p in cap["supply_contacts"]:
            paths.append(local(cap["capacitor"], p, cap["max_route_um"], "bypass"))
    for bank in t["power_banks"].values():
        a, b = bank["ports"]["ground"]
        dx, dy = [abs(x - y) for x, y in zip(points[a][:2], points[b][:2])]
        limit = abs(dx - dy) + ceil(hypot(min(dx, dy), min(dx, dy)))
        paths.append(local(a, b, limit, "ground"))
    result.update(
        native_fanout_ok=fan["ok"],
        native_connected=fan["connected"],
        native_open=fan["open"],
        missed=fan["missed"],
        reserved=fan["reserved"],
        expanded=fan["expanded"],
        counts=fan["counts"],
        explicit_unreachable=broken,
        local_paths=paths,
        native_access_ok=row.get("access", {}).get("ok"),
        native_access_missing=row.get("access", {}).get("missing"),
        fanout_sha256=identity(fan["routes"]),
        scope="Explicit endpoint diagnostic only. Plane pins require an actual attached via. No reservation is an edge.",
    )
    return result


def scan(data):
    return [
        diagnostic(t, row)
        for t, row in zip(data["alternatives"], data["layout"], strict=True)
    ]


if __name__ == "__main__":
    import json

    raw = json.loads(Path(sys.argv[1]).read_bytes())
    results = scan(raw)
    Path(sys.argv[2]).write_text(
        json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf8"
    )
    for r in results:
        print(
            r["status"],
            r.get("native_open"),
            r.get("explicit_unreachable"),
            len(r.get("reserved", [])),
        )
