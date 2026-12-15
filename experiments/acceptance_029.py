"""Independent v0.29 acceptance. Run at repo root. Never write into a prior release."""

from pathlib import Path
import collections
import hashlib
import json
import os
import sys

from stress_023 import requests, call, encode, save, read

BASE = Path("output/v0.28.0")
OUT = Path(os.environ.get("CHECK29", "build/s29/acceptance"))
PE = Path(os.environ.get("AIEDA_EXE", "target/release/aieda.exe")).resolve()
OLD = Path(os.environ.get("AIEDA_028", "build/s29/base.exe")).resolve()
CONTRACT = "54bca8e0ed1118d8b193f393b6d950df30480242d335075405b46fa6312ecc9c"
MANIFEST = "b68071b10037d3737982d4b527c5244ff3ba531681ee7cfced2a558d28650ddb"


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def frozen():
    assert sha(Path("docs/acceptance-v1.md")) == CONTRACT
    assert sha(BASE / "inventory.json") == MANIFEST
    old = read(BASE / "inventory.json")
    for name, digest in old["files"].items():
        p = (BASE / name).resolve(strict=True)
        assert p.is_relative_to(BASE.resolve()) and sha(p) == digest, name
    assert len(read(BASE / "A/thick.json")) == 1080
    for k in ["F", "F/revised", "F/follow", "G"]:
        assert len(read(BASE / k / "faults.json")["result"]["rows"]) == 513
    assert "CBUS4" in read(BASE / "G/trials/bank4/erc.json")["error"]
    s = read(BASE / "routing/stress.json")
    prior = {tuple(r["key"]): r for r in s["cases"]}
    assert len(prior) == len(s["cases"]) == 70
    decks = list(requests())
    assert len(decks) == len({k for k, _, _ in decks}) == 70
    for k, q, _ in decks:
        assert k[2] == q["board"]["budget"]
        assert hashlib.sha256(encode(q)).hexdigest() == prior[k]["digest"]
    high = [r for k, r in prior.items() if k[2] == 20000]
    reasons = collections.Counter(
        e.split()[0] for r in high for e in r["errors"].values()
    )
    assert reasons == {"budget": 90, "search_exhausted": 109}, reasons
    assert len(high) == 35 and sum(r["summary"]["ok"] for r in high) == 28
    assert sum(r["summary"]["connected"] for r in high) == 6021
    assert sum(r["summary"]["nets"] for r in high) == 6220
    print("frozen", len(old["files"]), len(decks), reasons, flush=True)
    return decks, prior


def inspect(board, runs):
    """Independent round-land stress oracle. Reconstruct from input, not engine pin tables."""
    from shapely import Point, LineString, STRtree, distance, box
    import numpy as np

    assert not board["planes"] and not board["pairs"]
    layers = collections.defaultdict(list)
    arcs, terminals = {}, {}
    graph, owners, probes, packages = [], [], [], []
    edge = box(0, 0, *board["size"]).boundary

    def add(k, shape, radius, levels):
        i = len(graph)
        graph.append(set())
        owners.append(k)
        assert all(x >= 0 and x <= w for x, w in zip(shape.bounds, board["size"] * 2))
        assert shape.distance(edge) >= 300 + radius
        for point, diameter in board["npth"]:
            assert shape.distance(Point(point)) >= 250 + radius + diameter / 2
        for layer in levels:
            assert 1 <= layer <= len(board["copper"])
            layers[layer].append((shape, radius, k, i))
        return i

    for p in board["parts"]:
        rot = p.get("rot", 0)
        assert rot in (0, 90, 180, 270)
        w, h = p["package"]["body"]
        if rot % 180:
            w, h = h, w
        cx, cy = p["at"]
        packages.append(box(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2))
        for pin, _, role, pos, land in p["package"]["sites"]:
            if role == "missing":
                continue
            a = p["package"]["lands"][land]
            assert not a["rect"] and a["size"][0] == a["size"][1]
            x, y = pos
            if p["bottom"]:
                x = -x
            for _ in range(rot // 90):
                x, y = -y, x
            at = Point(cx + x, cy + y)
            k = p["bind"][pin]
            assert k not in terminals
            terminals[k] = add(
                k, at, a["size"][0] / 2, [len(board["copper"]) if p["bottom"] else 1]
            )
    assert set(board["probes"]) == set(terminals)
    for r in runs:
        k = r["net"]
        assert k in terminals and k not in arcs
        pos, layer = r["probe"]
        assert layer in (1, len(board["copper"]))
        assert all(Point(pos).distance(package) >= 500 for package in packages)
        probes.append(pos)
        arcs[k] = add(k, Point(pos), 250, [layer])
        for a, b, layer in r["lines"]:
            assert a != b
            add(k, LineString([a, b]), board["line"] / 2, [layer])
        for v in r["vias"]:
            assert v["first"] < v["last"] and not v["nfp"]
            add(k, Point(v["at"]), v["land"] / 2, range(v["first"], v["last"] + 1))
    for i, (x, y) in enumerate(probes):
        assert all((x - a) ** 2 + (y - b) ** 2 >= 900**2 for a, b in probes[:i])
    objects = collections.Counter(owners)
    for marks in layers.values():
        shapes, radii, nets, nodes = zip(*marks)
        shapes = np.array(shapes)
        radii = np.array(radii)
        i, j = STRtree(shapes).query(
            shapes, predicate="dwithin", distance=radii + max(radii) + board["gap"]
        )
        keep = i < j
        i, j = i[keep], j[keep]
        gap = distance(shapes[i], shapes[j]) - radii[i] - radii[j]
        for x, y, g in zip(i, j, gap):
            if nets[x] != nets[y]:
                assert g + 1e-7 >= board["gap"], (nets[x], nets[y], g)
            elif g <= 1e-7:
                graph[nodes[x]].add(nodes[y])
                graph[nodes[y]].add(nodes[x])
    for k, end in arcs.items():
        found = {terminals[k]}
        stack = list(found)
        while stack:
            for neighbor in graph[stack.pop()] - found:
                stack.append(neighbor)
                found.add(neighbor)
        assert end in found, ("open", k)
        assert len(found) == objects[k], ("orphan copper", k)
    return sorted(terminals.keys() - arcs.keys())


def bench(engine, name, decks, prior):
    rows = []
    for k, q, _ in decks:
        v, t = call(dict(q, detail=True), engine)
        holes = inspect(q["board"], v["routes"])
        assert v["key"] == prior[k]["summary"]["key"]
        assert holes == sorted(v["open"]) and v["ok"] == (not holes)
        assert v["geometry_drc"] and v["nets"] == len(q["board"]["probes"])
        assert v["connected"] == v["nets"] - len(holes)
        if name == "base":
            for field in ("connected", "via", "expanded", "length_um", "open"):
                assert prior[k]["summary"][field] == v[field], (k, field)
        metrics = {
            s: v.get(s)
            for s in (
                "ok",
                "nets",
                "connected",
                "expanded",
                "via",
                "length_um",
                "search_us",
                "blocked_moves",
                "rip_wins",
            )
        }
        rows.append(
            dict(
                key=k,
                input=prior[k]["digest"],
                routes=hashlib.sha256(encode(v["routes"])).hexdigest(),
                **metrics,
                issues={n: v["errors"].get(n, "unknown") for n in holes},
                process=t,
                request_bytes=len(encode(dict(q, detail=True))),
            )
        )
        if holes:
            print(k, len(holes), flush=True)
    result = dict(engine=sha(engine), cases=rows)
    for budget in [1200, 20000]:
        items = [v for v in rows if v["key"][2] == budget]
        summary = {
            k: sum(r[k] for r in items)
            for k in (
                "ok",
                "connected",
                "nets",
                "expanded",
                "via",
                "length_um",
                "search_us",
            )
        }
        summary["peak_bytes_sampled"] = max(r["process"]["peak_bytes"] for r in items)
        result[str(budget)] = summary
        print(name, budget, summary, flush=True)
    save(OUT / f"{name}.json", result)


def inject(decks):
    _, q, _ = decks[0]
    r, _ = call(dict(q, detail=True), OLD)
    assert inspect(q["board"], r["routes"]) == []
    for failure in ("open", "short", "duplicate"):
        runs = json.loads(encode(r["routes"]))
        if failure == "open":
            runs[0]["lines"].clear()
        elif failure == "short":
            runs[0]["probe"] = runs[1]["probe"]
        else:
            runs.append(runs[0])
        try:
            inspect(q["board"], runs)
        except AssertionError:
            continue
        raise AssertionError(failure)
    print("rejected open, short and duplicate")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("checks require assertions")
    decks, prior = frozen()
    for task in sys.argv[1:]:
        if task in ("base", "inject"):
            assert sha(OLD) == read(BASE / "inventory.json")["engine"]
        if task == "inject":
            inject(decks)
        elif task in ("base", "new"):
            bench(OLD if task == "base" else PE, task, decks, prior)
        else:
            raise ValueError(task)
