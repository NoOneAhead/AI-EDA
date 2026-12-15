"""Bounded placement, round-trip constraint checks and independent NPTH replay."""
import argparse
from copy import deepcopy
from decimal import Decimal
from itertools import combinations
import json
import math
import os
from pathlib import Path
import re
import subprocess
import time


def check(ok, why):
    if not ok:
        raise ValueError(why)


def coupon(width, height):
    def edge(name, mounted):
        off = -2000 if mounted else 0
        pkg = dict(kind="coupon", body=[6400, 4000], height=500, tolerance=0,
                   court=150, body_offset=[0, off],
                   source=dict(scope="synthetic alignment coupon only"),
                   lands=dict(p=dict(size=[800, 2600], mask=[900, 2700],
                                     paste=[700, 2500], rect=True)), sites=[])
        nets = ["GND", "A", "B"]
        bind = {}
        for i, net in enumerate(nets):
            role = "source" if mounted and i == 0 else "passive"
            bind[str(i+1)] = net
            pkg["sites"].append([str(i+1), net, role, [(i-1)*1270, off], "p"])
        return dict(id=name, mpn="COUPON3", package=pkg, bind=bind)

    board = dict(size=[width, height], line=150, gap=150, grid=100, ground="GND",
                 process="ML23", copper=[18]*4, dielectric=[85, 1000, 80],
                 planes={"2": "GND"}, parts=[edge("J1", True), edge("J2", False)],
                 npth=[[[1500, 1500], 1500], [[width-1500, height-1500], 1500]],
                 overhang={"J1": ["left", 150]}, budget=1000, strategy="center",
                 coupled=[dict(nets=["A", "B"], pins=[["J1.2", "J1.3"], ["J2.2", "J2.3"]],
                               pitch=300, skew=50, free=6500, reference=2, stitch=2000)])
    return dict(op="arrange", board=board,
                placement=dict(edge={"J1": [["left", 0, 90]], "J2": [["right", 3000, 90]]},
                               near=[["J1.2", "J2.2", width-4900]],
                               npth=[["J1", [2700, -2000], 700]]))


def read_npth(path):
    holes, tools = [], {}
    current = None
    units = False

    def um(s):
        n = Decimal(s)*1000
        check(n == int(n), "coordinate precision")
        return int(n)

    for line in path.read_text("ascii").splitlines():
        if line == "METRIC":
            units = True
        elif line in {"G90", "M48", "M71", "%", "M30"}:
            continue
        elif m := re.fullmatch(r"T(\d+)C(\d+\.\d+)", line):
            tools[m[1]] = um(m[2])
        elif m := re.fullmatch(r"T(\d+)", line):
            current = tools[m[1]]
        elif m := re.fullmatch(r"X(\d+\.\d+)Y(\d+\.\d+)", line):
            check(units and current is not None, "NPTH units or tool")
            holes.append([[um(m[1]), um(m[2])], current])
        else:
            raise ValueError(line)
    return sorted(holes)


def mask_review(root):
    parts = json.loads((root/"library/usb_parts/parts.json").read_text("utf-8"))["parts"]
    process = json.loads((root/"library/hdi/parts23.json").read_text("utf-8"))["ML23"]
    rows = []
    for density in (24, 28):
        name = f"CP2102N-A02-GQFN{density}"
        pads = parts[name]["pads_um"]
        def gap(i, j):
            dimensions = [max(0, abs(pads[i][k]-pads[j][k])
                              - (pads[i][k+2]+pads[j][k+2])/2 - 2*60) for k in (0, 1)]
            return math.hypot(*dimensions)
        distance, a, b = min((gap(i, j), i+1, j+1) for i, j in combinations(range(len(pads)), 2))
        rows.append(dict(mpn=name, pair=[a, b], minimum_um=distance, expansion_um=60,
                         required_um=process["mask_bridge"], pass_mask=distance >= process["mask_bridge"]))
    return rows


def transform(part, point):
    x, y = point
    if part.get("bottom", False):
        x = -x
    for _ in range(part.get("rot", 0)//90):
        x, y = -y, x
    return x, y


def place_feedback(request, reserve_um, previous):
    """Tighten a copy. No saved coordinates, routes or process values are imported."""
    q = deepcopy(request)
    board = q["board"]
    parts = board["parts"]
    check(all("package" in p for p in parts), "feedback needs explicit package geometry")
    hub = max(parts, key=lambda p: len(p["package"]["sites"]))
    rules = board.setdefault("rules", {})
    evidence = dict(hub=hub["id"], reserve_um=reserve_um, changes=[])
    if reserve_um:
        check(0 < reserve_um <= 50000, "invalid reserve")
        limits = rules.setdefault("distance", [])
        for p in parts:
            if p is not hub and len(p["package"]["sites"]) == 2:
                rule = [hub["id"], p["id"], reserve_um, 50000]
                if rule not in limits:
                    limits.append(rule)
    if previous is None:
        return q, evidence
    result = previous.get("result", previous)
    check(result.get("ok") is False and result.get("open"), "expected failed detailed solve")
    old = result["board"]
    check(all(old[k] == board[k] for k in ("size", "grid", "line", "gap", "copper",
                                          "dielectric", "ground", "process")), "board mismatch")
    prior = {p["id"]: p for p in old["parts"]}
    check(set(prior) == {p["id"] for p in parts}, "different device sets")
    for p in parts:
        before = prior[p["id"]]
        check(all(before[k] == p[k] for k in ("mpn", "bind"))
              and all(before["package"].get(k) == p["package"].get(k)
                      for k in ("body", "body_offset", "court", "tolerance", "sites")),
              "pin or package mismatch")
    hub = prior[hub["id"]]
    edge = rules.get("edge", {}) | q.get("placement", {}).get("edge", {})
    fixed = set(rules.get("fixed", [])) | set(q.get("placement", {}).get("fixed", []))
    for net in sorted(result["open"]):
        ends = [(p, pin) for p in prior.values() for pin, value in p["bind"].items()
                if net == value]
        if len(ends) != 2 or not any(p is hub for p, pin in ends):
            continue
        for terminal, _ in ends:
            name = terminal["id"]
            if terminal is hub or name not in edge or name in fixed:
                continue
            sides = {x[0] for x in edge[name]}
            if len(sides) != 1:
                continue
            axis = 0 if sides.pop() in ("top", "bottom") else 1
            pin = next(pin for p, pin in ends if p is hub)
            pad = next(v[3] for v in hub["package"]["sites"] if v[0] == pin)
            local = transform(hub, pad)[axis]
            center = transform(hub, hub["package"].get("body_offset", [0, 0]))[axis]
            if local == center:
                continue
            package = terminal["package"]
            dimension = abs(transform(terminal, package["body"])[axis])
            half = dimension//2 + package["court"] + package["tolerance"]
            sign = 1 if local < center else -1
            window = rules.setdefault("window", {}).setdefault(name, [[0, 0], list(board["size"])])
            i = 1 if sign > 0 else 0
            bound = hub["at"][axis] + local + sign*half
            window[i][axis] = (min if sign > 0 else max)(window[i][axis], bound)
            check(window[0][axis] <= window[1][axis], "empty feedback window")
            evidence["changes"].append(dict(net=net, terminal=name, hub_pin=pin, axis=axis,
                                            pin_um=hub["at"][axis]+local, half_um=half,
                                            window=deepcopy(window)))
    check(evidence["changes"], "no projected two-terminal edge failures")
    return q, evidence


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--exe", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--request", type=Path, help="optional separate HDI arrange request")
    ap.add_argument("--reserve-um", type=int, default=0)
    ap.add_argument("--feedback", type=Path, help="previous detailed failed solve for same geometry")
    args = ap.parse_args()
    check(args.request or not (args.reserve_um or args.feedback), "missing original request")
    root, out, exe = args.root.resolve(), args.out.resolve(), args.exe.resolve()
    out.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ, AIEDA_LIBRARY=str(root/"library"), RAYON_NUM_THREADS="2")
    costs = {}

    def call(tag, request, fab=None, error=None):
        text = json.dumps(request).encode()
        (out/f"{tag}-input.json").write_bytes(text)
        before = time.monotonic()
        cmd = [exe, "hdi", "-"] + (["--out", fab] if fab else [])
        r = subprocess.run(cmd, env=env, cwd=root, input=text, capture_output=True, timeout=120)
        costs[tag] = dict(exit_code=r.returncode, elapsed_ms=round((time.monotonic()-before)*1000, 3))
        (out/f"{tag}.json").write_bytes(r.stdout)
        value = json.loads(r.stdout)
        if error:
            check(r.returncode != 0 and error in value.get("error", ""), (tag, value.get("error")))
        else:
            check(r.returncode == 0 and value.get("ok"), (tag, value.get("error"), value.get("open")))
        return value

    rows = []
    for w, h in [(36000, 22000), (31000, 19000)]:
        q = coupon(w, h)
        z = call(f"place-{w}", q)
        again = call(f"repeat-{w}", q)
        check(z == again and not z["routed"] and not z["qualified"], "determinism and status")
        board = z["board"]
        a, b = board["parts"]
        check(a["at"][0] == 0 and b["at"][0] == w-3000 and a["at"][1] == b["at"][1],
              "pair centering or origin")
        expected = board["npth"]+[[[2000, a["at"][1]+2700], 700]]
        check(z["mounts"] == expected, "rotation")
        fab = out/f"fab-{w}"
        solved = call(f"solve-{w}", dict(op="solve", board=board, detail=True), fab)
        verify = call(f"check-{w}", dict(op="check", board=board, routes=solved["routes"]))
        check(verify["geometry_drc"] and verify["coupled"], "placement replay")
        check(read_npth(fab/"NPTH_L1-L4.drl") == sorted(expected), "drill replay")
        rows.append(dict(size_um=board["size"], tried=z["tried"], key=z["key"],
                         drills=len(expected), length_um=verify["coupled"][0]["length_um"]))

    def reject(tag, board, why):
        call(tag, dict(op="check", board=board, routes=solved["routes"]), error=why)
    bad = deepcopy(board)
    bad["parts"][0]["at"][0] += 1
    reject("bad-edge", bad, "edge")
    bad = deepcopy(board)
    bad["rules"]["near"][0][2] = 100
    reject("bad-distance", bad, "proximity")
    bad = deepcopy(board)
    bad["npth"].append(expected[-1])
    reject("bad-drill", bad, "NPTH keepout")
    bad = deepcopy(q)
    bad["placement"]["fixed"] = ["J1"]
    call("missing-anchor", bad, error="missing at")
    bad = deepcopy(q)
    bad["placement"]["npth"][0][1] = [0, -2000]
    call("pin-conflict", bad, error="mount-to-pad")
    # Isolate the projection formula with a synthetic open-net diagnostic.
    # This injection never contributes routed or measured evidence.
    inject = dict(ok=False, open=["B"], board=board)
    before = deepcopy(q)
    projected, meta = place_feedback(q, 0, inject)
    check(q == before and len(meta["changes"]) == 1, "projection mutation")
    lower_y = a["at"][1] + 1270 - (6400//2 + 150)
    check(projected["board"]["rules"]["window"]["J2"][0][1] == lower_y, "edge projection")
    call("projection", projected)
    broken = deepcopy(inject)
    broken["board"]["parts"][0]["bind"]["1"] = "other"
    try:
        place_feedback(q, 0, broken)
    except ValueError as e:
        check("mismatch" in str(e), "wrong diagnostic")
    else:
        raise ValueError("feedback mismatch accepted")
    summary = dict(scope="software-only coupons", qualified=False, measured=False, coupons=rows,
                   mask=mask_review(root), costs=costs)
    if args.request:
        q = json.loads(args.request.read_text("utf-8-sig"))
        check(q.get("op") == "arrange", "expected arrange")
        if args.reserve_um or args.feedback:
            previous = json.loads(args.feedback.read_text("utf-8-sig")) if args.feedback else None
            q, meta = place_feedback(q, args.reserve_um, previous)
            summary["projection"] = meta
        probe = call("optional", q)
        summary["optional"] = dict(key=probe["key"], tried=probe["tried"], routed=False)
    text = json.dumps(summary, ensure_ascii=False, indent=2)
    (out/"summary.json").write_text(text+"\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
