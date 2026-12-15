"""Zero transfer for floating branches in the ideal strip/port model.

A powered component attaching through one articulation has no voltage
gradient in any unexcited branch. Replace uncertain support only where a
combinatorial proof applies to that exact source, sink and observation.
"""

from collections import defaultdict
from .components import model
from .plane import planes, need


def partitions(graph, pins):
    result = {}

    def component(start, cut):
        q = [start]
        seen = set()
        while q:
            v = q.pop()
            if v != cut and v not in seen:
                seen.add(v)
                q.extend(graph[v])
        return seen

    need(len(component(next(iter(pins.values())), None)) == len(graph), "connectivity")
    for pin, cut in pins.items():
        seen = set()
        for v in graph[cut]:
            if v in seen:
                continue
            side = component(v, cut)
            seen.update(side)
            other = [
                name for name, val in pins.items() if val not in side and val != cut
            ]
            side_pins = [name for name, val in pins.items() if val in side]
            for name in side_pins:
                for a in [pin, *other]:
                    for b in [pin, *other]:
                        if a == b:
                            continue
                        result[pin, name, a, b] = pin
                        result[name, pin, a, b] = pin
    return result


def proof(src):
    result = {}
    for layer, net, sheet in planes(src["board"], src["routes"]):
        pins, arcs = model(src, net)
        g = defaultdict(set)
        for u, v, r in arcs:
            need(r > 0, "positive resistance")
            g[u].add(v)
            g[v].add(u)
        # A complete contact clique over-connects the sheet. It cannot
        # create an artificial articulation between two peripheral pins.
        taps = [(layer, x, y) for x, y, d in sheet.contacts]
        for tap in taps:
            g[tap].update(taps)
        result.update(partitions(g, pins))
    return result
