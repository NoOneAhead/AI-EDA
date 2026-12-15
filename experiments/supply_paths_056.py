"""Read explicit endpoints independently of plane connections or polygon intersections."""

from collections import defaultdict
from heapq import heappop, heappush
from math import hypot, ceil
from supply_trials_056 import need


def graph(run, b, top):
    q = defaultdict(list)

    def edge(a, z, d):
        q[a].append((z, d))
        q[z].append((a, d))

    for a, z, layer in run["lines"]:
        x, y = abs(a[0] - z[0]), abs(a[1] - z[1])
        need(x + y > 0 and (x * y == 0 or x == y), "angle")
        need(
            1 <= layer <= len(b["copper"]) and str(layer) not in b["planes"],
            "trace layer",
        )
        if top and layer != 1:
            continue
        edge((*a, layer), (*z, layer), ceil(hypot(x, y)))
    if not top:
        for v in run["vias"]:
            need(
                v["drill"] == "through"
                and v["first"] == 1
                and v["last"] == len(b["copper"])
                and not v["nfp"]
                and [v["tool"], v["finished"], v["land"]] == b["through_um"],
                "hole",
            )
            edge((*v["at"], 1), (*v["at"], v["last"]), 0)
    return q


def shortest(q, seed):
    heap = [(0, seed)]
    dist = {}
    while heap:
        cost, k = heappop(heap)
        if k in dist:
            continue
        dist[k] = cost
        for u, d in q.get(k, []):
            if u not in dist:
                heappush(heap, (cost + d, u))
    return dist


def paths(t, row, pads):
    b = row["placement"]["board"]
    r = row["fanout"]
    keys = {pin: net for net, pins in t["schematic"]["nets"].items() for pin in pins}

    def start(k):
        return (*pads[k][:2], 1)

    routes = {p["net"]: p for p in r["routes"]}
    need(len(routes) == len(r["routes"]), "duplicate run")
    explicit = {(p["from"], p["to"]): p for p in r["bypass"]}
    top = {k: graph(run, b, True) for k, run in routes.items()}
    allc = {k: graph(run, b, False) for k, run in routes.items()}
    mandatory = []
    for group in t["bypass_banks"]:
        cap = group["capacitor"]
        for pin in group["supply_contacts"]:
            line = explicit.get((cap, pin))
            n = keys[cap]
            need(keys[pin] == n and line and line["net"] == n, "broken bypass identity")
            length = shortest(top[n], start(pin)).get(start(cap))
            near = hypot(*(x - y for x, y in zip(pads[cap][:2], pads[pin][:2])))
            ok = (
                length is not None
                and near <= group["near_um"]
                and length <= group["max_route_um"]
            )
            mandatory.append(
                dict(
                    pin=pin,
                    cap=cap,
                    upper_um=length,
                    limit_um=group["max_route_um"],
                    native=line["ok"],
                    explicit=ok,
                )
            )
    need(len(explicit) == len(mandatory) == len(r["bypass"]), "missing or duplicate")
    grounds = []
    for bank in t["power_banks"].values():
        for pin in bank["ports"]["ground"]:
            net = keys[pin]
            dist = shortest(top[net], start(pin))
            lengths = [
                dist[(*v["at"], 1)]
                for v in routes[net]["vias"]
                if (*v["at"], 1) in dist
            ]
            ok = net in b["planes"].values() and bool(lengths)
            grounds.append(
                dict(pin=pin, explicit=ok, length_um=min(lengths, default=None))
            )
    connected = {}
    for net, edges in allc.items():
        if net in b["planes"].values():
            continue
        pins = [k for k, v in keys.items() if v == net]
        need(len(pins) > 0, "nonexistent net")
        dist = shortest(edges, start(pins[0]))
        connected[net] = [pin for pin in pins if start(pin) not in dist]
    cost = r["counts"]
    need(
        max(cost.values()) <= b["budget"]
        and sum(cost.values()) == r["expanded"] <= 350000,
        "quota",
    )
    return dict(
        native_status=row["status"],
        reported_open=r["open"],
        missed=r["missed"],
        mandatory=mandatory,
        all_mandatory=all(x["native"] and x["explicit"] for x in mandatory),
        ground=grounds,
        count=cost,
        unreachable={k: v for k, v in connected.items() if v},
        expanded=r["expanded"],
    )
