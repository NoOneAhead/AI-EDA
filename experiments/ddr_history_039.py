"""Regenerate early AM3358 routing inputs without a board template.

Use --route to re-run a chosen family on the current solver. Never compare
new routes against older measurements without recording the solver revision.
"""
import argparse
import hashlib
from itertools import combinations, product
import json
import os
from pathlib import Path
import subprocess
from ddr_039 import ROOT, load, save, replay, require


def points(part):
    return {part["bind"][id_]: complex(*at) for id_, _, _, at, _ in part["package"]["sites"]
            if id_ in part["bind"]}


def projection(exe, source, family):
    # Early coupons used an isolated two-pin external interface with the
    # original 50 um per-side mask, 400 um court and 100 um body tolerance.
    strict = family.endswith("-strict")
    coupon = family.split("-")[0] + ("" if strict else "_geometry")
    result, _ = replay(exe, source | {"coupon": coupon, "stack": "initial"})
    request = result["request"]
    board = request["board"]
    first, second, header = board["parts"]
    for p in (first, second):
        p.pop("bottom")
        for land in p["package"]["lands"].values():
            if land.get("paste_offsets") is None:
                land.pop("paste_offsets", None)
    pkg = header["package"]
    size = pkg["lands"]["1"]["size"]
    pkg.update(kind="SMT", tolerance=100, court=400,
               source={"url": pkg["source"]["ref"]},
               lands={"pad": {"size": size, "paste": size,
                              "mask": [n + 100 for n in size], "rect": True}})
    for site in pkg["sites"]:
        site[4] = "pad"
    header.pop("rot")
    header.pop("bottom")
    header["at"] = [board["size"][0] // 2, 2 * size[1]]
    board["pairs"]=sorted(pair for pair in board["pairs"] if pair[1].startswith("DQS"))
    return request


def arrangements(request):
    a, b = request["board"]["parts"][:2]
    rank = []
    keys = ["CK", "DQS0", "DQS1"]
    for i, j in product(range(4), repeat=2):
        m = {k: p * 1j**i for k, p in points(a).items()}
        n = {k: p * 1j**j for k, p in points(b).items()}
        x = [(m[k] + m[k + "_N"]).imag / 2 for k in keys]
        y = [(n[k] + n[k + "_N"]).imag / 2 for k in keys]
        crossed = sum((x[g] - x[h]) * (y[g] - y[h]) < 0 for g, h in combinations(range(3), 2))
        dy = sorted(int(v - w) for v, w in zip(x, y))[1]
        span = sum(p["package"]["body"][r % 2] for p, r in ((a, i), (b, j))) // 2
        costs = {k: abs(complex(span + 3000, dy) + n[k] - m[k]) for k in m}
        rank.append((crossed, max(costs[k] for k in keys), sum(costs.values()), 90*i, 90*j, dy, span))
    return sorted(rank)


def candidates(family, order):
    if family == "alternates":
        for index, (_, _, _, i, j, shift, span) in enumerate(order):
            for sep, dy in [(3000, shift), (5000, shift), (7000, shift), (3000, 0)]:
                yield f"v{index}-{sep}-{dy}", i, j, span + sep, dy
        return
    idx = 0
    # Four independent orientation probes retained from the second run.
    for i0, j0 in ((270, 270), (270, 180), (180, 270), (180, 0)):
        _, _, _, i, j, mid, span = next(r for r in order if r[3:5] == (i0, j0))
        for sep, adj in product((3000, 5000, 7000), (0, -800, -400, 400, 800, 1600, -1600, 2400, -2400)):
            dy = mid + adj
            yield f"{idx:03d}_r{i}-{j}_sep{sep}_dy{dy}", i, j, span + sep, dy
            idx += 1


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--exe", default=os.getenv("AIEDA_EXE", "aieda"))
    p.add_argument("--out", type=Path, default=ROOT / "build/ddr-history-039")
    p.add_argument("--route", choices=("alternates", "bus", "power", "bus-strict", "power-strict"))
    args = p.parse_args()
    source = load(ROOT / "examples/acceptance/ddr.json")
    history = {}
    for family in ("alternates", "bus", "power", "bus-strict", "power-strict"):
        directory = args.out / ("alternates" if family == "alternates" else "extend-" + family)
        directory.mkdir(parents=True, exist_ok=True)
        q = projection(args.exe, source, "bus" if family == "alternates" else family)
        a, b = q["board"]["parts"][:2]
        trials = {}
        for key, i, j, dx, dy in candidates(family, arrangements(q)):
            for part, angle, sign in [(a, i, -1), (b, j, 1)]:
                part["rot"] = angle
                part["at"] = [(w + sign * shift)//2 for w, shift in zip(q["board"]["size"], (dx, dy))]
            path = directory / (key + ".json")
            save(path, q)
            trial = {"sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            if args.route == family:
                raw = subprocess.run([args.exe, "hdi", str(path)], stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, check=False)
                result = json.loads(raw.stdout)
                if raw.returncode:
                    trial["error"] = result.get("error")
                    trial["ok"] = False
                else:
                    check, _ = replay(args.exe, {"op": "check", "board": q["board"], "routes": result["routes"]})
                    trial.update(ok=check["ok"], open=check["open"])
                save(directory / (key + ".result.json"), result)
            trials[key] = trial
        require(len(trials) == (64 if family == "alternates" else 108), "missing history")
        history[family] = trials
    save(args.out / "history.json", history)
    print(json.dumps({k: len(v) for k, v in history.items()}))


if __name__ == "__main__":
    main()
