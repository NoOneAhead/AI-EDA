"""Replay power routing and independently cut each subset of up to N-1 drilled trunks.

This is a geometric check of the submitted centers, not a simulation of the copper
polygons or the current transfer capacity of any interconnect or component.
"""

from argparse import ArgumentParser
from itertools import combinations
from collections import defaultdict
from math import dist, comb
from common_024 import EXE, Path, run, read, save, sha, deepcopy


def review(result):
    board = result["board"]
    policy = board["rules"]["power"]
    widths = board["rules"]["width_um"]
    nets = {r["net"]: r for r in result["routes"]}
    pins = {p["id"]: p for p in result["pins"]}
    assert len(nets) == len(result["routes"]) and len(policy["paths"]) == len(widths)
    assert {p["net"] for p in policy["paths"]} == set(widths)
    report = []
    for spec in policy["paths"]:
        name = spec["net"]
        route = nets[name]
        target = widths[name]
        layers = range(1, len(board["copper"]) + 1)
        planes = [int(layer) for layer, net in board["planes"].items() if net == name]
        hubs = [("plane", layer) for layer in planes]
        full = set()
        graph = defaultdict(set)
        aux = []

        def link(a, z):
            graph[a].add(z)
            graph[z].add(a)

        for i, (a, z, layer) in enumerate(route["lines"]):
            wa = route.get("width_um", {}).get(str(i), target)
            u = (*a, layer)
            v = (*z, layer)
            if wa >= target:
                link(u, v)
                full.update([u, v])
            else:
                aux.append((u, v, wa, dist(a, z)))
        points = []
        necks = []
        for key in spec["terminals"]:
            pin = pins[key]
            assert pin["net"] == name
            v = (*pin["at"], pin["l"])
            if pin["land"].get("pth_um"):
                for layer in layers:
                    link(v, (*pin["at"], layer))
                for layer in planes:
                    link(v, ("plane", layer))
            elif v not in full:
                eligible = [
                    (z if a == v else a, w, d)
                    for a, z, w, d in aux
                    if v in (a, z)
                    and (z if a == v else a) in full
                    and 2 * w >= target
                    and d <= policy["neck_max_um"]
                ]
                assert len(eligible) == 1, (key, "neck", eligible)
                v = eligible[0][0]
                necks.append((key, *eligible[0][1:]))
            points.append(v)
        banks = set()
        for i, h in enumerate(route["vias"]):
            assert h["drill"] == "through" and not h.get("backdrill")
            for layer in layers:
                v = (*h["at"], layer)
                if layer in h.get("nfp", []):
                    continue
                if v in full:
                    link(v, i)
                    banks.add(i)
                if layer in planes:
                    link(("plane", layer), i)
        checks = 0
        required = set(points + hubs)
        if comb(len(banks), min(len(banks), spec["vias"] - 1)) > 200000:
            raise ValueError("Independent exhaustive hole removal over budget")
        for cut in combinations(sorted(banks), min(len(banks), spec["vias"] - 1)):
            seen = {points[0]}
            stack = [points[0]]
            while stack:
                for n in graph[stack.pop()]:
                    if n not in seen and n not in cut:
                        seen.add(n)
                        stack.append(n)
            assert required <= seen, (name, cut, required - seen)
            checks += 1
        report.append(
            dict(
                net=name,
                neck=necks,
                terminals=len(points),
                wide_barrels=len(banks),
                removal_sets=checks,
            )
        )
    return report


def replay(source, out):
    out.mkdir(parents=True, exist_ok=False)
    request = read(source)
    assert request["op"] == "arrange"
    placed = run(request, strict=False)
    save(out / "placed.json", placed)
    assert placed.get("ok"), placed.get("error")
    base = dict(op="solve", solver="power", board=placed["board"], detail=True)
    report = dict(
        source_sha256=sha(source),
        exe_sha256=sha(EXE),
        cases={},
        negative={},
        measured=False,
        qualified=False,
    )

    def case(tag, q):
        save(out / tag / "input.json", q)
        r = run(q, strict=False)
        save(out / tag / "result.json", r)
        row = {
            k: r[k]
            for k in (
                "ok",
                "expanded",
                "open",
                "errors",
                "via",
                "search_us",
                "error",
                "connected",
                "nets",
            )
            if k in r
        }
        report["cases"][tag] = row
        if "expanded" in r:
            cost = r["diagnostic"]["work"]
            assert sum(cost.values()) == r["expanded"] and all(
                x <= q["board"]["budget"] for x in cost.values()
            )
            if "board_limit" in q:
                assert r["expanded"] <= q["board_limit"]
        if r.get("ok"):
            check = run(
                dict(op="check", board=q["board"], routes=r["routes"]), strict=False
            )
            save(out / tag / "recheck.json", check)
            assert check.get("ok"), check
            row["audit"] = review(r)
        return r

    r = case("nominal", base)
    for limit in [0, 1]:
        assert not case(f"budget-{limit}", dict(base, board_limit=limit)).get("ok")
    # Deliberate adverse cases against the unchanged route reader.
    if r.get("ok"):

        def reject(tag, q):
            err = run(q, strict=False)
            save(out / tag / "negative.json", err)
            assert not err.get("ok"), tag
            report["negative"][tag] = err.get("error", err.get("open"))

        q = dict(op="check", board=base["board"], routes=r["routes"])
        neg = deepcopy(q)
        specs = neg["board"]["rules"]["power"]["paths"]
        specs[0]["terminals"][0] = specs[1]["terminals"][0]
        reject("foreign-pin", neg)
        neg = deepcopy(q)
        for item in neg["routes"]:
            if item["net"] in neg["board"]["planes"].values() and item["vias"]:
                item["vias"].pop(0)
                reject("missing-barrel", neg)
                break
        neg = deepcopy(q)
        for item in neg["routes"]:
            if item["net"] in neg["board"]["rules"]["width_um"] and item["lines"]:
                item["width_um"] = {
                    str(i): neg["board"]["line"] for i in range(len(item["lines"]))
                }
                reject("only-thin", neg)
                break
        neg = deepcopy(q)
        item = neg["routes"][0]
        item["width_um"] = {str(len(item["lines"])): neg["board"]["line"]}
        reject("invalid-segment", neg)
    for tag in ("back", "wide", "no-neck", "reverse-edge", "rot180"):
        q = deepcopy(base)
        b = q["board"]
        if tag in ("reverse-edge", "rot180"):
            if tag == "rot180":
                sides = {
                    "left": "right",
                    "right": "left",
                    "top": "bottom",
                    "bottom": "top",
                }
                for rules in b["rules"].get("edge", {}).values():
                    for row in rules:
                        row[0] = sides[row[0]]
                        row[2] = (row[2] + 180) % 360
            for a in b["parts"]:
                a["at"] = [n - x for x, n in zip(a["at"], b["size"])]
                a["rot"] = (a.get("rot", 0) + 180) % 360
        elif tag == "back":
            for g in request["groups"]:
                for a in b["parts"]:
                    if a["id"] == g["members"][-1]:
                        a["bottom"] = not a.get("bottom", False)
        else:
            for k in b["rules"]["width_um"]:
                b["rules"]["width_um"][k] = 1600
            if tag == "no-neck":
                b["rules"]["power"]["neck_max_um"] = 0
        variant = case(tag, q)
        if tag == "wide" and variant.get("ok") and r.get("ok"):
            invalid = deepcopy(q["board"])
            invalid["rules"]["power"]["neck_max_um"] = 0
            if any(row["neck"] for row in report["cases"][tag]["audit"]):
                reject(
                    "forbid-existing-neck",
                    dict(op="check", board=invalid, routes=variant["routes"]),
                )
    save(out / "summary.json", report)
    for tag, row in report["cases"].items():
        print(
            tag,
            row.get("ok"),
            row.get("connected"),
            row.get("expanded"),
            row.get("errors", row.get("error")),
        )
    print(report["negative"])


def matrix(board, out):
    rows = []
    for width in (None, 1000, 5000, 10000, 15000, 20000, 25000, 30000, 40000, 50000):
        q = dict(op="solve", solver="power", board=board, detail=True)
        if width is not None:
            q["mixed_bin_um"] = width
        result = run(q, strict=False)
        path = out / str(width or "base")
        save(path / "input.json", q)
        save(path / "result.json", result)
        row = {
            k: result[k]
            for k in (
                "ok",
                "error",
                "nets",
                "connected",
                "open",
                "errors",
                "expanded",
                "search_us",
                "length_um",
                "via",
            )
            if k in result
        }
        row["bin_um"] = width
        cost = result.get("diagnostic", {}).get("work", {})
        if cost:
            assert (
                max(cost.values()) <= board["budget"]
                and sum(cost.values()) == result["expanded"]
            )
        if result.get("ok"):
            check = run(
                dict(op="check", board=board, routes=result["routes"]), strict=False
            )
            save(path / "check.json", check)
            assert check.get("ok"), check.get("error")
            row["audit"] = review(result)
        rows.append(row)
        print(
            out,
            width,
            row.get("connected"),
            row.get("error", row.get("open")),
            flush=True,
        )
    save(
        out / "matrix.json",
        dict(
            cases=rows,
            measured=False,
            qualified=False,
            exe_sha256=sha(EXE),
            scope="Independent full per-net budget for each trial. The union is not a single run.",
        ),
    )


def dual(source, out):
    out.mkdir(parents=True, exist_ok=False)
    for delay in [False, True]:
        q = read(source)
        q.update(stage="place", detail=True, delay_logic=delay)
        path = out / ("delay" if delay else "base")
        result = run(q, strict=False)
        save(path / "design.json", result)
        if result.get("placed"):
            matrix(result["placement"]["board"], path)
        else:
            print("Placement failed", result.get("error", result.get("status")))


if __name__ == "__main__":
    a = ArgumentParser()
    a.add_argument("source", type=Path)
    a.add_argument("out", type=Path)
    a.add_argument("--phase", action="store_true")
    args = a.parse_args()
    (dual if args.phase else replay)(args.source, args.out)
