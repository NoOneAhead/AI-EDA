"""Independent readback for detailed MCU + analog_capture composition.
Usage: python experiments/compose_review_050.py response.json [--faults]
"""
import argparse
from collections import defaultdict
from copy import deepcopy
from heapq import heappush, heappop
import json
from math import isqrt
from pathlib import Path

LIBRARY = Path(__file__).resolve().parents[1] / "library" / "hdi"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def norm(v):
    if isinstance(v, list):
        return [norm(item) for item in v]
    if isinstance(v, dict):
        return {k: norm(item) for k, item in v.items()
                if item not in (None, [], {}) and not (item is False and k in ("bottom", "smd"))}
    return v


def d2(p, q):
    return (p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2


def length(a, b):
    n = d2(a, b)
    require(n > 0, "empty segment")
    return isqrt(n - 1) + 1


def top(run, start, end):
    graph = defaultdict(list)
    for a, b, layer in run["lines"]:
        if layer == 1:
            graph[tuple(a)].append((tuple(b), length(a, b)))
            graph[tuple(b)].append((tuple(a), length(a, b)))
    pending = [(0, start)]
    seen = set()
    while pending:
        cost, point = heappop(pending)
        if point == end:
            return cost
        if point in seen:
            continue
        seen.add(point)
        for dest, weight in graph[point]:
            if dest not in seen:
                heappush(pending, (cost + weight, dest))
    raise ValueError("missing explicit top path")


def poses(board, library, input_count=2):
    coords, nets, edge = {}, {}, {}
    windows = board["rules"]["window"]
    for p in board["parts"]:
        name, (x, y), r = p["id"], p["at"], p["rot"]
        require(name not in coords and not p.get("bottom") and r in (0, 90, 180, 270), "top pose")
        coords[name] = x, y
        pkg = p.get("package") or library[p["mpn"]]
        require(not pkg.get("body_offset"), "off-origin body unsupported")
        if name in windows:
            (left, low), (right, high) = windows[name]
            w, h = pkg["body"]
            if r % 180:
                w, h = h, w
            require(left <= x - w/2 <= x + w/2 <= right and
                    low <= y - h/2 <= y + h/2 <= high, "part window")
        for pin, _, role, (u, v), _ in pkg["sites"]:
            a, b = [(u, v), (-v, u), (-u, -v), (v, -u)][r // 90]
            k = name + "." + pin
            require(k not in coords, "duplicate terminal")
            coords[k] = x + a, y + b
            if pin in p["bind"]:
                require(role not in ("nc", "unused", "reserved"), "bound NC")
                nets[k] = p["bind"][pin]
        # A remated input retains its output/return pin roles. The catalog
        # and the harness are checked separately against the original brief.
        remated_input = ("termination_sha256" in pkg["source"] and
                         [t[2] for t in pkg["sites"]] == ["output", "passive"] and
                         p["bind"].get("2") == board["ground"])
        if (remated_input or all(s[1].startswith("CONTACT") for s in pkg["sites"])) and name in windows:
            if left == 0 or right == board["size"][0]:
                space = x if left == 0 else board["size"][0] - x
                require(r in (90, 270) and 0 < space <= 5000, "analog connector edge")
                edge[name] = space
    require(len(edge) == input_count, "edge input connector count")
    return coords, nets, edge


def readback(plan, limits, sol, library, candidate=False, *, input_count=2):
    require(sol["ok"] and not sol.get("open") and not sol.get("missed"), "incomplete solve")
    board = sol["board"]
    original = deepcopy(plan["board"])
    actual = deepcopy(board)
    require(len(actual["parts"]) == len(original["parts"]), "parts count")
    for a, b in zip(original["parts"], actual["parts"]):
        require("at" not in a, "preset position")
        b.pop("at")
        b.pop("rot")
        a.pop("rot", None)
    if candidate:
        actual.pop("probes", None)
    rules = original["rules"]
    for key in ("edge", "near"):
        if key in plan["placement"]:
            require(key not in rules, "ambiguous placement rule")
            rules[key] = plan["placement"][key]
    require(norm(actual) == norm(original), "changed input geometry, rules, package or netlist")
    pos, nets, edge = poses(board, library, input_count)
    widths = rules["width_um"]
    require(set(widths) == {path["net"] for path in rules["power"]["paths"]}, "power nets")
    for path in rules["power"]["paths"]:
        expected = {k for k, n in nets.items() if n == path["net"]}
        require(expected == set(path["terminals"]) and path["vias"] >= 1, "power terminals")
    rows = {}
    for a, z, r in rules["near"]:
        require(d2(pos[a], pos[z]) <= r*r, "near")
        if nets[a] in widths and nets[a] == nets[z]:
            rows[a, z] = r
    # Supply placement constraints are distinct from short bypass copper.
    # Remove only the exact registered pair after checking both endpoints,
    # the separation policy and the measured distances above.
    split = sol.get("port", {}).get("external_output")
    if split:
        out = split["reg"] + ".5"
        load = split["port"][0]
        bias = split["preload"] + ".1"
        gap = min(board["size"]) * 11 // 40
        require(nets[out] == nets[bias] == nets[load] == "VEXT", "separate output")
        require([split["local"], split["reg"], gap, 64000] in rules["distance"], "regulator gap")
        centers = {p["id"]: p["at"] for p in board["parts"]}
        spacing = d2(centers[split["local"]], centers[split["reg"]])
        require(gap**2 <= spacing <= 64000**2, "regulator separation")
        require(rows.pop((out, load), None) == gap*3//2, "output reach")
        require(rows.pop((bias, out), None) == 7500, "preload reach")
    require(len(rows) == len(limits) and rows == {(a,z): r for a,z,r,_ in limits}, "links")
    routes = {v["net"]: v for v in sol["routes"]}
    require(len(routes) == len(sol["routes"]) and routes.keys() == set(nets.values()), "route keys")
    bypass = {}
    for a, b, radius, limit in limits:
        bound = top(routes[nets[a]], pos[a], pos[b])
        require(bound <= limit and d2(pos[a], pos[b]) <= radius**2, "bypass over limit")
        bypass[a] = bound
    clocks = {}
    for net in ("OSCIN", "OSCOUT"):
        run = routes[net]
        require(not run["vias"] and all(z == 1 for _, _, z in run["lines"]), "clock changes layer")
        bound = sum(length(a, b) for a, b, _ in run["lines"])
        require(0 < bound <= 16000, "clock length")
        pins = [pos[k] for k, n in nets.items() if n == net]
        for other in pins[1:]:
            top(run, pins[0], other)
        clocks[net] = bound
    return dict(parts=len(board["parts"]), nets=len(routes), connectors_um=edge,
                explicit_path_um=bypass, clocks_um=clocks)


def fault_test(plan, limits, sol, library):
    cases = {
        'gap': lambda x: x['board'].__setitem__('gap', 90),
        'power width': lambda x: x['board']['rules']['width_um'].__setitem__('VIN', 100),
        'power port': lambda x: x['board']['rules']['power']['paths'][0]['terminals'].pop(),
        'edge inset': lambda x: x['board']['rules'].__setitem__('edge_um', 300),
        'artificial freeze': lambda x: x['board']['rules']['fixed'].append(x['board']['parts'][0]['id']),
        'chip binding': lambda x: max(x['board']['parts'], key=lambda p: len(p['bind']))['bind'].popitem(),
        'part deletion': lambda x: x['board']['parts'].pop(),
        'clock via': lambda x: next(r for r in x['routes'] if r['net'] == 'OSCIN')['vias'].append({}),
        'clock break': lambda x: next(r for r in x['routes'] if r['net'] == 'OSCOUT')['lines'].pop(),
        'power break': lambda x: next(r for r in x['routes'] if r['net'] == 'VREF')['lines'].clear(),
        'access lost': lambda x: next(p for p in x['board']['parts']
                                      if p.get('package') and p['package']['sites'][0][1].startswith('CONTACT')
                                      and p['package']['kind'].startswith("TSM"))['at'].__setitem__(0, 7000),
        'proximity': lambda x: x['board']['rules']['near'].pop(),
        'extra copper net': lambda x: x['routes'].append(deepcopy(x['routes'][0])),
    }
    for name, change in cases.items():
        damaged = deepcopy(sol)
        change(damaged)
        try:
            readback(plan, limits, damaged, library)
        except ValueError:
            continue
        raise AssertionError("undetected " + name)
    return list(cases)


def invoke(exe, query):
    import subprocess
    proc = subprocess.run([str(exe.resolve()), "hdi", "-"], capture_output=True,
                          input=json.dumps(query).encode("utf-8"), timeout=1800)
    obj = json.loads(proc.stdout)
    require(proc.returncode == 0 and not obj.get("error"), str(obj.get("error", proc.returncode)))
    return obj


def cold(exe, result):
    check = invoke(exe, {"op": "check", "board": result["board"], "routes": result["routes"]})
    require(check["ok"] and check["geometry_drc"] and check["power_paths"]["ok"], "cold HDI verification")
    return {"open": check["open"], "power_paths": len(check["power_paths"]["paths"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--library", type=Path, default=LIBRARY)
    parser.add_argument("--faults", action="store_true")
    parser.add_argument("--exe", type=Path, help="also run cold HDI checks, required for hardware_brief input")
    args = parser.parse_args()
    library = json.loads((args.library / "index.json").read_bytes())["entries"]
    library.update(json.loads((args.library / "parts23.json").read_bytes()))
    response = json.loads(args.input.read_bytes())
    if response.get("op") == "hardware_brief":
        require(args.exe is not None, "--exe required to generate the design")
        response = invoke(args.exe, {**response, "detail": True})
    d = response.get("design", response)
    plan, limits, sol = d["request"], d["bypass"], d["solution"]
    result = {"scope": "projection, hard constraints and explicit top-layer paths only",
              "production": False, "geometry": readback(plan, limits, sol, library)}
    review = response.get("review", d.get("review", {}))
    if review.get("candidate"):
        access = review["candidate"]
        result["access"] = readback(plan, limits, access, library, True)
    if args.exe:
        result["cold"] = cold(args.exe, sol)
        if review.get("candidate"):
            result["cold_access"] = cold(args.exe, review["candidate"])
    if args.faults:
        result["faults_rejected"] = fault_test(plan, limits, sol, library)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
