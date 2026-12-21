"""Cold check of complete HDI DDR routes plus an independent graph on actual terminal centers."""

from collections import defaultdict
import math
from common_024 import read, run, save, sha
from pathlib import Path
import argparse


def inspect(r):
    board = r["board"]
    n = len(board["copper"])
    heights = [0.0]
    for i, g in enumerate(board["dielectric"]):
        heights.append(
            heights[-1] + g + (board["copper"][i] + board["copper"][i + 1]) / 2
        )
    nodes = defaultdict(set)
    for p in r["pins"]:
        if p["net"]:
            nodes[p["net"]].add((*p["at"], p["l"]))
    roots = {}

    def find(a):
        while roots.setdefault(a, a) != a:
            roots[a] = roots[roots[a]]
            a = roots[a]
        return a

    def connect(k, x, y):
        nodes[k].update((x, y))
        roots[find((k, x))] = find((k, y))

    active = set()
    lengths = {}
    for trace in r["routes"]:
        k = trace["net"]
        assert k not in active
        active.add(k)
        span = 0.0
        for a, z, layer in trace["lines"]:
            span += math.dist(a, z)
            connect(k, (*a, layer), (*z, layer))
        visible = set(nodes[k])
        for via in trace["vias"]:
            assert via["first"] == 1 and via["last"] == n and not via["nfp"]
            a = via["at"]
            contact = []
            for layer in range(1, n + 1):
                if board["planes"].get(str(layer)) == k:
                    connect(k, ("sheet", layer), (*a, layer))
                if (*a, layer) in visible:
                    contact.append(heights[layer - 1])
                connect(k, (*a, layer), (*a, 1))
            if contact:
                span += max(contact) - min(contact)
        lengths[k] = span
    if "ground_pour_pitch_um" in board.get("rules", {}):
        # Independently require the original graph, including the return
        # barrels, before letting the overlapping ground strokes join it.
        # No signal centre, timed length or pin membership can be repaired
        # by a pour. Only geometrically witnessed copper contacts are edges.
        from copy import deepcopy
        from inner_pour import undo
        from peer_origin_061 import need

        contacts = []
        prior = deepcopy(r["routes"])
        undo(board, r["diagnostic"], prior, joins=contacts)
        bare = board | dict(rules={k:v for k,v in board["rules"].items() if k != "ground_pour_pitch_um"})
        baseline = inspect(r | dict(board=bare, routes=prior))
        need(not baseline["disconnected"] and not baseline["remaining"], "pour bypassed missing centres")
        for net, a, b in contacts:
            need(net == board["ground"] and a in nodes[net] and b in nodes[net], "pour contact endpoint")
            connect(net, a, b)
    missing = set()
    for k, v in nodes.items():
        if k not in active or len({find((k, x)) for x in v}) != 1:
            missing.add(k)
    conflicts = set()
    above = []
    absent = []
    evaluated = 0
    for a, z, t in board["pairs"]:
        if {a, z} & missing:
            absent.append([a, z])
            continue
        evaluated += 1
        delta = abs(lengths[a] - lengths[z])
        if delta > t + 1e-8:
            conflicts.update((a, z))
            above.append([a, z, delta, t])
    for item in r["diagnostic"]["length_pairs"]:
        for k, t in zip(item["nets"], item["length_um"]):
            assert abs(lengths[k] - t) < 1e-7, (k, lengths[k], t)
    return dict(
        connected_centers=len(nodes) - len(missing),
        disconnected=sorted(missing),
        above=above,
        evaluated=evaluated,
        unevaluated=absent,
        remaining=sorted(missing | conflicts),
    )


def verify(q, r, exe, target):
    def subset(v, w):
        if isinstance(v, dict):
            return all(k in w and subset(x, w[k]) for k, x in v.items())
        if isinstance(v, list):
            return len(v) == len(w) and all(subset(x, y) for x, y in zip(v, w))
        return v == w

    assert subset(q["board"], r["board"])
    work = r["diagnostic"]["work"]
    assert sum(work.values()) == r["expanded"] <= q["board_limit"]
    assert max(work.values(), default=0) <= q["board"]["budget"]
    check = run(
        {"op": "check", "board": q["board"], "routes": r["routes"]},
        strict=False,
        exe=exe,
    )
    save(target / "cold.json", check)
    assert (
        check["geometry_drc"] and check["open"] == r["open"] and not check["qualified"]
    )
    assert r["connected"] == r["nets"] - len(r["open"])
    witness = inspect(r)
    save(target / "centers.json", witness)
    assert witness["remaining"] == r["open"], (
        target,
        set(witness["remaining"]) ^ set(r["open"]),
    )
    names = {p["net"] for p in r["pins"] if p["net"]}
    assert len(names) == 110
    planes = set(q["board"]["planes"].values())
    coupled = {k for c in q["board"]["coupled"] for k in c["nets"]}
    controlled = {k for a, z, _ in q["board"]["pairs"] for k in (a, z)} - coupled
    groups = {
        "plane": planes,
        "differential": coupled,
        "length_controlled_single": controlled,
        "other": names - planes - coupled - controlled,
    }
    routed = {x["net"] for x in r["routes"]}
    sectors = {
        g: dict(
            total=len(v),
            runs=len(routed & v),
            centers=len(v - set(witness["disconnected"])),
            accepted=len(v - set(r["open"])),
            missing=sorted(v & set(witness["disconnected"])),
        )
        for g, v in groups.items()
    }
    assert sum(v["accepted"] for v in sectors.values()) == r["connected"]
    return dict(
        groups=sectors,
        connected=r["connected"],
        net_count=r["nets"],
        open=r["open"],
        reasons=r["errors"],
        centers=witness["connected_centers"],
        matched=witness["evaluated"] - len(witness["above"]),
        evaluated=witness["evaluated"],
        length_rules=len(q["board"]["pairs"]),
        captured=len(r["coupled"]),
        expanded=r["expanded"],
        per_net_max=max(work.values(), default=0),
        elapsed_us=r["search_us"],
        cold=True,
        full=r["ok"],
        qualified=False,
        measured=False,
    )


def faults(q, exe):
    q = q | dict(bus_access="cluster")
    for budget in (0, 1, 2, 3, 101):
        r = run(q | dict(board_limit=budget), strict=False, exe=exe)
        assert not r["ok"] and r["expanded"] <= budget
    for name in ("mixed", "typo"):
        reject = q | (
            {"solver": "mixed"} if name == "mixed" else {"bus_access": "typo"}
        )
        r = run(reject, strict=False, exe=exe)
        assert "error" in r, r.keys()


def negative(request, r, exe):
    board = request["board"]
    excluded = (
        set(r["open"])
        | set(board["planes"].values())
        | {n for c in board["coupled"] for n in c["nets"]}
    )
    target = next(
        (row for row in r["routes"] if row["net"] not in excluded and row["lines"]),
        None,
    )
    if target is None:
        return []
    k = target["net"]
    q = {"op": "check", "board": board, "routes": r["routes"]}
    drop = q | {"routes": [v for v in r["routes"] if v["net"] != k]}
    missing = run(drop, strict=False, exe=exe)
    assert k in missing["open"]
    duplicate = q | {"routes": r["routes"] + [target]}
    assert "error" in run(duplicate, strict=False, exe=exe)
    outside = target | {"lines": target["lines"] + [[[-10, -10], [-10, 1200], 1]]}
    broken = drop | {"routes": drop["routes"] + [outside]}
    assert "error" in run(broken, strict=False, exe=exe)
    return ["missing_run", "duplicate_run", "outside_copper"]


def main():
    arg = argparse.ArgumentParser()
    arg.add_argument("--exe", required=True, type=Path)
    arg.add_argument("--placements", type=Path, required=True)
    arg.add_argument("--out", type=Path, required=True)
    arg.add_argument("--names", nargs="*")
    arg.add_argument(
        "--policies", nargs="+", default=["reserve", "cluster", "cluster_match"]
    )
    arg.add_argument(
        "--recover",
        action="store_true",
        help="Additional cluster_match replay with terminal recovery",
    )
    opt = arg.parse_args()
    if opt.recover:
        opt.policies = ["cluster_match"]
    exe = opt.exe.resolve()
    cases = opt.names or sorted(
        p.parent.name for p in opt.placements.glob("*/request.json")
    )
    assert cases
    out = opt.out
    rows = []
    for name in cases:
        path = opt.placements / name / "request.json"
        q = read(path)
        assert q["op"] == "solve" and q["solver"] == "bus" and "routes" not in q
        b = q["board"]
        assert (len(b["parts"]), len(b["pairs"]), q["board_limit"], b["budget"]) == (
            173,
            90,
            1_500_000,
            30_000,
        )
        if opt.recover:
            q["bus_recover"] = True
        if not rows:
            faults(q, exe)
        for mode in opt.policies:
            folder = out / name / mode
            request = q | {"detail": True}
            if mode != "reserve":
                request["bus_access"] = mode
            save(folder / "request.json", request)
            r = run(request, strict=False, exe=exe)
            save(folder / "solution.json", r)
            row = verify(request, r, exe, folder)
            if opt.recover:
                proof = next(
                    (v for v in r["diagnostic"]["rounds"] if "direct_branch" in v), None
                )
                assert proof is not None or r["expanded"] == q["board_limit"] or r["ok"]
                row["bus_recover"] = True
                row["repair_adopted"] = bool(proof and proof["adopted"])
            row["counterexamples"] = negative(request, r, exe)
            rows.append(dict(case=name, source_sha256=sha(path), policy=mode, **row))
            print(
                name,
                mode,
                row["connected"],
                row["matched"],
                row["evaluated"],
                row["expanded"],
                flush=True,
            )
            save(
                out / "summary.json",
                dict(
                    binary_sha256=sha(exe), cases=rows, qualified=False, measured=False
                ),
            )


if __name__ == "__main__":
    main()
