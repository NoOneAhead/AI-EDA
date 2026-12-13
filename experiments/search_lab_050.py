"""Small independent search experiment on two deterministic synthetic graphs.
No fabrication claims. Unit costs, legal grid cells, one via costs 12 steps.
The same cells/ends are used by all solvers. Code uses only the stdlib.
"""
from heapq import heappop, heappush
import json
from statistics import median
import time
import tracemalloc

W, H, N = 96, 64, 2
A, B = (4, 32, 0), (91, 32, 0)
INF = 10**9


def fixture(dense):
    walls = set()
    for layer in range(N):
        for i in range(1, 9):
            if not dense and (i + layer) % 3:
                continue
            gap = (11 + 17*i + 25*layer) % (H-8) + 4 if dense else 25+layer*13
            for y in range(H):
                if abs(y-gap) > (1 if dense else 4):
                    walls.add((10*i, y, layer))
    return walls


def edges(node, walls, w, h, jumps):
    x, y, l = node
    for dx, dy in ((1, 0), (-1, 0), (0, -1), (0, 1)):
        for i in range(1, 9 if jumps else 2):
            a, b = x+dx*i, y+dy*i
            v = a, b, l
            if not (0 <= a < w and 0 <= b < h) or v in walls:
                break
            if i in (1, 4, 8):
                yield v, i
    if (x, y, 1-l) not in walls:
        yield (x, y, 1-l), 12


def astar(walls, start=A, end=B, weight=1, dense=False, jumps=False, w=W, h=H):
    # Use the same queue, tie break and predecessors to isolate distance storage.
    dist = [INF]*(w*h*N) if dense else {}
    path = {start: None}

    def ix(p):
        x, y, z = p
        return (z*h+y)*w+x if dense else p

    def val(p):
        return dist[ix(p)] if dense else dist.get(p, INF)

    dist[ix(start)] = 0
    q = [(0, 0, start)]
    expanded = 0
    while q:
        _, g, u = heappop(q)
        if val(u) != g:
            continue
        expanded += 1
        if u == end:
            chain = []
            while u is not None:
                chain.append(u)
                u = path[u]
            return g, expanded, chain[::-1]
        for v, c in edges(u, walls, w, h, jumps):
            if g+c < val(v):
                dist[ix(v)] = g+c
                path[v] = u
                estimate = abs(v[0]-end[0])+abs(v[1]-end[1])+12*(v[2] != end[2])
                heappush(q, (g+c+weight*estimate, g+c, v))
    return INF, expanded, []


def bidirectional(walls):
    queues = [[(0, A)], [(0, B)]]
    ds = [{A: 0}, {B: 0}]
    prev = [{A: None}, {B: None}]
    best, meet, expanded = INF, None, 0
    while queues[0] and queues[1] and sum(q[0][0] for q in queues) < best:
        i = int(queues[0][0][0] > queues[1][0][0])
        cost, u = heappop(queues[i])
        if cost != ds[i][u]:
            continue
        expanded += 1
        for v, step in edges(u, walls, W, H, False):
            alt = cost+step
            if alt >= ds[i].get(v, INF):
                continue
            ds[i][v], prev[i][v] = alt, u
            heappush(queues[i], (alt, v))
            combined = alt + ds[1-i].get(v, INF)
            if combined < best:
                meet, best = v, combined
    assert meet is not None
    paths = []
    for table in prev:
        p, chain = meet, []
        while p is not None:
            chain.append(p)
            p = table[p]
        paths.append(chain)
    return best, expanded, paths[0][::-1]+paths[1][1:]


def hierarchy(walls):
    # Optimistic 4x4 occupancy. A tile with any free cell is usable in the
    # coarse graph. Search the surrounding corridor, then widen or go global.
    blocks = {}
    for x, y, z in walls:
        k = x//4, y//4, z
        blocks[k] = blocks.get(k, 0)+1
    _, count, hint = astar({k for k, v in blocks.items() if v == 16},
                           (1, 8, 0), (22, 8, 0), w=W//4, h=H//4)
    for halo in (1, 3, None):
        blocked = set(walls)
        if halo:
            corridor = {(x+i, y+j) for x, y, _ in hint for i in range(-halo, halo+1)
                        for j in range(-halo, halo+1)}
            blocked.update((x, y, l) for l in range(N) for x in range(W) for y in range(H)
                           if (x//4, y//4) not in corridor)
        cost, nodes, chain = astar(blocked)
        count += nodes
        if chain:
            return cost, count, chain
    raise ValueError("no route")


def measure(walls):
    result = {}
    for name, search in [("dijkstra", lambda x: astar(x, weight=0)), ("bidirectional", bidirectional),
                         ("astar", astar), ("dense", lambda x: astar(x, dense=True)),
                         ("weight2", lambda x: astar(x, weight=2)), ("corridor", hierarchy),
                         ("adaptive_edges", lambda x: astar(x, jumps=True))]:
        times = []
        for _ in range(5):
            start = time.perf_counter_ns()
            cost, nodes, chain = search(walls)
            times.append(round((time.perf_counter_ns()-start)/1e6, 4))
        assert chain[0] == A and chain[-1] == B
        assert sum(dict(edges(a, walls, W, H, True))[z] for a, z in zip(chain, chain[1:])) == cost
        tracemalloc.start()
        assert search(walls) == (cost, nodes, chain)
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        result[name] = dict(cost=cost, expanded=nodes, vias=sum(a[2] != b[2] for a, b in zip(chain, chain[1:])),
                            peak_python_bytes=peak, ms=times, p50_ms=median(times), p95_ms=max(times), worst_ms=max(times))
    assert len({result[n]["cost"] for n in ("dijkstra", "bidirectional", "astar", "dense", "adaptive_edges")}) == 1
    return result


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("assertions required")
    print(json.dumps({k: measure(fixture(k == "dense")) for k in ("sparse", "dense")}, indent=2))
