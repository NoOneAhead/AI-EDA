"""Exhaustive two-signal PCB abstraction. Run with python -I -S route_probe.py.
No EDA or other dependencies. Coordinates are grid indices, not physical units.
"""
from collections import defaultdict, deque
from functools import cache
from itertools import pairwise
import json
import sys
from time import perf_counter_ns

PADS = {"A": (0, 0, 0), "B": (0, 2, 0), "P0": (4, 0, 0), "P1": (4, 2, 0)}
VIAS = {(1, 1), (3, 1)}
FIXED = (("A", "P1"), ("B", "P0"))
SWAPPED = (("A", "P0"), ("B", "P1"))


def neighbours(p, two_layers):
    x, y, layer = p
    for i, j in ((x+1, y), (x, y+1), (x, y-1), (x-1, y)):
        if 0 <= i <= 4 and 0 <= j <= 2:
            yield (i, j, layer)
    if two_layers and (x, y) in VIAS:
        yield (x, y, 1-layer)


def top_paths(path, goal, forbidden):
    if path[-1] == goal:
        yield path
        return
    for p in neighbours(path[-1], False):
        if p not in path and p not in forbidden:
            yield from top_paths(path+(p,), goal, forbidden)


def shortest(start, goal, occupied, two_layers):
    queue = deque([(start,)])
    seen = set(occupied) | {start}
    while queue:
        path = queue.popleft()
        if path[-1] == goal:
            return path
        for p in neighbours(path[-1], two_layers):
            if p not in seen:
                seen.add(p)
                queue.append(path+(p,))


def score(paths):
    vias = sum(a[2] != b[2] for path in paths for a, b in pairwise(path))
    return vias, sum(len(path)-1 for path in paths) - vias


def best_route(mapping, allow_vias):
    # Both ends are on top. A simple path changing layers must use both
    # vias, so at least one of the two disjoint paths is entirely on top.
    best = None
    for first in (0, 1):
        src, dst = (PADS[k] for k in mapping[first])
        a, b = (PADS[k] for k in mapping[1-first])
        for p in top_paths((src,), dst, {a, b}):
            # Minimize via count first. For a fixed p, all paths that change
            # layers have exactly two vias, so breadth-first search suffices.
            q = shortest(a, b, p, False)
            if q is None and allow_vias:
                q = shortest(a, b, p, True)
            if q is not None:
                pair = (p, q) if first == 0 else (q, p)
                if best is None or score(pair) < score(best):
                    best = pair
    return best


def conductors(paths):
    return {tuple(sorted(segment)) for path in paths for segment in pairwise(path)}


def read_contacts(edges):
    # No net names or routing decisions as input. Only undirected edges
    # and known pad coordinates. This reconstructs terminal connectivity.
    graph = defaultdict(set)
    for a, b in edges:
        graph[a].add(b)
        graph[b].add(a)
    contacts = set()
    for pad in PADS.values():
        stack, region = [pad], {pad}
        while stack:
            for p in graph[stack.pop()] - region:
                stack.append(p)
                region.add(p)
        contacts.add(tuple(sorted(k for k, p in PADS.items() if p in region)))
    return tuple(sorted(contacts))


def run(route=best_route):
    results = []
    cases = (("frozen", (FIXED,), True), ("swappable", (FIXED, SWAPPED), True),
             ("frozen_top", (FIXED,), False), ("swappable_top", (FIXED, SWAPPED), False))
    for name, options, two_layers in cases:
        proposals = []
        for mapping in options:
            paths = route(mapping, two_layers)
            if paths is not None:
                if read_contacts(conductors(paths)) != mapping:
                    raise RuntimeError("Connectivity mismatch")
                proposals.append((score(paths), mapping, paths))
        if not proposals:
            results.append(dict(case=name, status="UNSAT_GRID"))
            continue
        (vias, steps), mapping, paths = min(proposals)
        results.append(dict(case=name, status="SOLVED_GRID", vias=vias, steps=steps,
                            binding=dict(mapping), rebind=mapping != FIXED, paths=paths))

    signatures = [(r.get("vias"), r.get("steps"), r.get("rebind")) for r in results]
    if signatures != [(2, 12, False), (0, 8, True), (None, None, None), (0, 8, True)]:
        raise RuntimeError(signatures)

    copper = conductors(results[1]["paths"])
    broken = copper - {((1, 0, 0), (2, 0, 0))}
    bridged = copper | {((2, 0, 0), (2, 1, 0)), ((2, 1, 0), (2, 2, 0))}
    checks = {"opened": read_contacts(broken) != SWAPPED,
              "bridged": read_contacts(bridged) != SWAPPED,
              "stale_binding": read_contacts(copper) != FIXED}
    if not all(checks.values()):
        raise RuntimeError(checks)
    return {"cases": results, "rejected": checks}


def wire(data):
    return json.dumps(data, separators=(",", ":"))


def benchmark(rounds=60):
    """One cache per batch, on a single immutable board. No cross-run hits."""
    reference = run()
    times = {"direct": [], "shared": []}
    for i in range(-4, rounds):
        for mode in (("direct", "shared") if i % 2 else ("shared", "direct")):
            start = perf_counter_ns()
            route = cache(best_route) if mode == "shared" else best_route
            result = run(route)
            elapsed = perf_counter_ns() - start
            if result != reference:
                raise RuntimeError("A candidate or a check changed")
            if mode == "shared":
                hits, misses, _, _ = route.cache_info()
                route.cache_clear()
            if i >= 0:
                times[mode].append(elapsed)
    # Entries keep statuses, counts, binding and recheck flags. Only detailed
    # path coordinates stay local until a consumer asks for them.
    summary = {**reference, "cases": [
        {k: v for k, v in case.items() if k != "paths"}
        for case in reference["cases"]]}
    def stats(values):
        vals = sorted(values)
        return {f"p{rank}_ms": round(vals[(rank*len(vals)+99)//100-1]/1e6, 3)
                for rank in (50, 95)}
    return {"python": sys.version.split()[0], "batches_per_variant": rounds,
            "batch_size": len(reference["cases"]), "direct_calls": hits+misses,
            "shared_calls": misses, "results_identical": True,
            "timing": {name: stats(t) for name, t in times.items()},
            "full_bytes": len(wire(reference).encode("utf-8")),
            "summary_bytes": len(wire(summary).encode("utf-8"))}


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--bench"]):
        raise SystemExit("Usage: python -I -S route_probe.py [--bench]")
    print(wire(benchmark() if sys.argv[1:] else run()))
