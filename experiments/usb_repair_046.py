"""Cold replay, alternate-contact path extraction, numerical and negative controls."""

import argparse
from collections import defaultdict
from copy import deepcopy
from functools import lru_cache
from itertools import product
import json
import math
from pathlib import Path
import subprocess

from link_optimize_042 import cam, check, direct, geometry, load, save
from section_reference import reference


def replay(exe, request, out=None):
    args = [str(exe), "hdi", "-"]
    if out:
        args += ["--out", str(out)]
    proc = subprocess.run(
        args, input=json.dumps(request).encode(), capture_output=True, timeout=600
    )
    check(proc.stdout, str(proc.stderr)[:500])
    return json.loads(proc.stdout)


def nodes(board, lib):
    by_id = {}
    for p in board["parts"]:
        pkg = p.get("package") or lib[p["mpn"]]
        layer = len(board["copper"]) if p.get("bottom") else 1
        for tag, _, role, (x, y), _ in pkg["sites"]:
            if role == "missing":
                continue
            k = p["id"] + "." + tag
            check(k not in by_id, "duplicate pad")
            by_id[k] = (*cam.trans(p, x, y), layer)
    return by_id


def path(route, start, finish, tvs):
    # Reconstruct from raw centre lines, independent of Rust path reports.
    edges = defaultdict(list)
    line_count = 0
    for u, v, layer in route["lines"]:
        a, b = (*u, layer), (*v, layer)
        edges[a].append(b)
        edges[b].append(a)
        line_count += 1
    for v in route["vias"]:
        a, b = (*v["at"], v["first"]), (*v["at"], v["last"])
        edges[a].append(b)
        edges[b].append(a)
        line_count += 1
    seen, work = {start: None}, [start]
    while work:
        x = work.pop()
        for y in edges[x]:
            if y not in seen:
                seen[y] = x
                work.append(y)
    check(len(seen) == len(edges) == line_count + 1, "not a single tree")
    pts = [finish]
    while pts[-1] != start:
        pts.append(seen[pts[-1]])
    check(tvs in pts, "data ESD bypassed")
    return list(zip(pts[1:], pts[:-1]))[::-1]


def sections(path_a, path_b):
    # Integrate actual axial overlap at every break in its projected interval.
    result = defaultdict(float)
    for a, b in path_a:
        if a[2] != b[2]:
            continue
        layer = a[2]
        if a[0] != b[0] and a[1] != b[1]:
            result[(layer, 0)] += math.dist(a[:2], b[:2])
            continue
        i = 0 if a[1] == b[1] else 1
        lo, hi = sorted((a[i], b[i]))
        candidates, cuts = [], {lo, hi}
        for x, y in path_b:
            if x[2] != layer or y[2] != layer or x[1 - i] != y[1 - i]:
                continue
            start = max(lo, min(x[i], y[i]))
            end = min(hi, max(x[i], y[i]))
            if start < end:
                candidates.append((start, end, abs(x[1 - i] - a[1 - i])))
                cuts.update((start, end))
        order = sorted(cuts)
        for u, v in zip(order, order[1:]):
            pitch = min((p for x, y, p in candidates if x <= u and y >= v), default=0)
            result[(layer, pitch)] += v - u
    return result


def compare_paths(solution, lib):
    c = solution["candidate"]
    board = c["board"]
    pins = nodes(board, lib)
    routes = {t["net"]: t for t in c["routes"]}
    (p,) = board["coupled"]
    # Frozen physical identities for this public engineering run only.
    expected = {"primary": ["J1.6", "J1.7"], "reverse": ["J1.8", "J1.5"]}
    check(
        p["pins"] == [expected[solution["orientation"]], ["U1.4", "U1.5"]],
        "endpoint pin assignment",
    )
    paths = [
        path(
            routes[k], pins[p["pins"][0][j]], pins[p["pins"][1][j]], pins[f"D1.{j + 1}"]
        )
        for j, k in enumerate(p["nets"])
    ]
    spans = [sections(paths[0], paths[1]), sections(paths[1], paths[0])]
    hot = set(spans[0]) | set(spans[1])
    total = sum(board["copper"]) + sum(board["dielectric"])
    check(total == 800, "stack thickness changed")
    rail_lengths = [
        sum(math.dist(a[:2], z[:2]) if a[2] == z[2] else total for a, z in rail)
        for rail in paths
    ]
    delay = []
    for key in ("audit", "refined_audit"):
        data = solution[key]
        check(
            data["ok"] and data["geometry_drc"] and not data["open"],
            "cold geometry or original link",
        )
        (pair,) = data["link"]["pairs"]
        geometry_row = pair["geometry"]
        for native, exact in zip(geometry_row["length_um"], rail_lengths):
            check(abs(native - exact) < 5, "rounded path length")
        check(
            geometry_row["uncoupled_max_um"] <= p["free"]
            and geometry_row["skew_um"] <= p["skew"]
            and max(pair["stub_um"]) <= p["max_stub_um"],
            "length",
        )
        for corner, x in zip(pair["corners"], c["link"]["corners"], strict=True):
            full = corner["full_trunk"]
            check(full["ok"], "unverified reference or impedance")
            pieces = {(s["layer"], s["pitch_um"]): s for s in full["sections"]}
            check(
                pieces.keys() == hot and len(pieces) == len(full["sections"]),
                "omitted section",
            )
            times = []
            for j in range(2):
                depth = sum(board["dielectric"]) * x["dielectric_scale"] + sum(
                    board["copper"]
                )
                t = sum(
                    depth * 1e6 * math.sqrt(x["er"]) / 299792458
                    for a, b in paths[j]
                    if a[2] != b[2]
                )
                for idx, row in pieces.items():
                    length = spans[j].get(idx, 0)
                    check(abs(length - row["length_um"][j]) < 1e-6, "section length")
                    t += length * 1e6 * row["delay_s_m"]
                check(abs(t - full["delay_ps"][j]) < 1e-6, "integrated flight time")
                times.append(t)
            check(
                max(times) <= c["link"]["max_delay_ps"]
                and abs(times[0] - times[1]) <= c["link"]["max_skew_ps"],
                "delay target",
            )
            delay.append(times)
    return dict(
        orientation=solution["orientation"],
        lengths_um=rail_lengths,
        max_delay_ps=max(max(t) for t in delay),
        max_skew_ps=max(abs(a - b) for a, b in delay),
        section_types=len(hot),
        limits="Timing integrates native speeds on independent paths.",
    )


@lru_cache(maxsize=128)
def solve(width, copper, height, er, gap, mesh):
    return float(
        reference(
            dict(width_um=width, copper_um=copper, height_um=height, er=er, gap_um=gap),
            mesh,
        )
    )


def stress(board, link):
    # Additional sensitivity only. No laminate or board-fabrication proof.
    h = board["dielectric"][0]
    t = board["copper"][0]
    w = board["line"]
    pitch = board["coupled"][0]["pitch"]
    result = []
    for low, x in (
        (True, max(link["corners"], key=lambda x: x["er"])),
        (False, min(link["corners"], key=lambda x: x["er"])),
    ):
        for foil, delta in product((t - 1, t, t + 1), (0, 2)):
            z = w - 2 * x["etch_um"] + (delta if low else -delta)
            gap = pitch - z if low else 0
            values = [
                solve(z, foil, h * x["dielectric_scale"], x["er"], gap, g)
                for g in (2.0, 1.0)
            ]
            result.append(
                dict(
                    copper_um=foil,
                    width_um=z,
                    gap_um=gap,
                    er=x["er"],
                    added_width_magnitude_um=delta,
                    dielectric_scale=x["dielectric_scale"],
                    direct_ohm=values,
                    inside=link["min_ohm"] <= values[-1] <= link["max_ohm"],
                )
            )
    return dict(
        mesh_um=[2, 1],
        rows=result,
        scope="Auxiliary thickness +/-1 um and total width +/-2 um perturbations at opposite stress ends. These are not supplier tolerances or complete corner envelopes.",
    )


def controls(exe, spec, original, solution):
    errors = {}

    def rejected(name, q):
        r = replay(exe, q)
        check(r.get("error") or r.get("ok") is False, name)
        errors[name] = r.get("error") or r.get("status") or r["link"]["metrics"]

    for title, options in (
        ("zero trials", {"trials": 0}),
        ("overflow", {"trials": 9}),
        ("false authority", {"protocol": True}),
        ("no margin", {"min_trace_reserve_um": -1}),
    ):
        rejected(title, original | dict(options=options))
    for key, v in [
        ("budget", 2**64 - 1),
        ("link", spec["link"] | dict(full_trunk=False)),
    ]:
        rejected(key, original | dict(design=spec | {key: v}))

    for x in solution["screens"]:
        orientation = x["orientation"]
        q = deepcopy(x["candidate"])
        q["board"]["coupled"][0]["pins"][0].reverse()
        rejected(orientation + " polarity", q)
        q = deepcopy(x["candidate"])
        ground = next(r for r in q["routes"] if r["net"] == "GND")
        ground["lines"] = [r for r in ground["lines"] if r[2] != 3]
        rejected(orientation + " missing return", q)
        q = deepcopy(x["candidate"])
        q["board"]["coupled"][0]["max_stub_um"] = 100
        rejected(orientation + " stub", q)
        q = deepcopy(x["candidate"])
        d = next(r for r in q["routes"] if r["net"] == "DP")
        d["lines"] = [r for r in d["lines"] if r[2] != 4]
        rejected(orientation + " missing L4", q)
        q = deepcopy(x["candidate"])
        q["link"]["max_ohm"] = 94
        rejected(orientation + " stricter impedance", q)
    return errors


def history(exe, root, lib, baseline):
    src = root / "output/v0.42.0/link-candidates/usb_historical"
    first, previous = load(src / "source.json"), load(src / "result.json")
    check(first["link"] == previous["candidate"]["link"], "changed historical target")
    prior = load(root / "output/v0.41.0/briefs/5/crosscheck.json")["worst"]
    check(first["board"]["dielectric"][0] == 75, "historical 75um")
    z = [float(reference(prior["section"], mesh)) for mesh in (2.0, 1.0, 0.75)]
    check(
        all(abs(a - b) < 1e-5 for a, b in zip(z, prior["direct"], strict=True))
        and z[-1] > first["link"]["max_ohm"],
        "independent hard failure lost",
    )
    selected = previous["selected"]
    check(
        selected["key"] == baseline["previous_optimization"]["selected"]["key"],
        "74um key changed",
    )
    cases = {}
    for variant in (first, previous["candidate"]):
        q = deepcopy(variant)
        height = q["board"]["dielectric"][0]
        clearance = geometry(q["board"], q["routes"], lib)
        q["op"] = "check"
        forward = replay(exe, q)
        check(forward["ok"], "old forward screening regression")
        q["board"]["coupled"][0]["pins"][0] = ["J1.8", "J1.5"]
        reverse = replay(exe, q)
        check(
            not reverse.get("ok") and "pair spacing or decoupled" in str(reverse),
            "old reverse failure lost",
        )
        cases[str(height)] = dict(
            key=forward["link"]["board_key"],
            reverse=reverse,
            headroom=clearance,
            direct_ohm=z if height == 75 else direct(previous),
        )
    return cases


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--exe", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument(
        "--wider",
        action="store_true",
        help="Separate rerouting experiment using an expanded line width.",
    )
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = ap.parse_args()
    root, exe, dst = args.root.resolve(), args.exe.resolve(), args.out.resolve()
    dst.mkdir(parents=True, exist_ok=False)
    brief = load(root / "examples/acceptance/usb-margin.json")
    spec = replay(exe, brief | dict(stage="compile", detail=True))["spec"]
    check(
        spec == load(root / "examples/acceptance/usb-return.json"),
        "public request changed",
    )
    original = dict(op="usb_repair", design=spec, detail=True)
    save(dst / "request.json", original)
    z = replay(exe, original)
    save(dst / "result.json", z)
    check(
        z["link_ok"] and not z["ok"] and z["status"] == "stress_failed",
        "must retain heat failure",
    )
    check(
        z["trials"] == len(z["history"]) <= 4
        and z["proposals"] >= z["trials"]
        and all(not x["link_ok"] and x["reason"] for x in z["history"][:-1]),
        "lost failed plans",
    )
    c = z["candidate"]
    for tag in ("source", "design", "access"):
        save(dst / (tag + ".json"), c[tag])
    d, a = c["design"], c["access"]
    lib = load(root / "library/hdi/index.json")["entries"] | load(
        root / "library/hdi/parts23.json"
    )
    before = history(exe, root, lib, z["baseline"])
    check(
        c["source"]
        == spec
        | dict(
            line_um=z["selected"]["line_um"],
            pitch_um=z["selected"]["pitch_um"],
            launch=spec["launch"]
            | dict(
                outer_um=z["selected"]["outer_um"],
                fold_reserve_um=z["selected"]["fold_reserve_um"],
            ),
            detail=True,
        ),
        "altered source",
    )
    reroute = replay(exe, c["source"])
    check(
        all(
            reroute[k] == d[k]
            for k in ("board", "bom", "nets", "nc", "electrical", "link")
        )
        and reroute["result"]["routes"] == d["result"]["routes"],
        "nonrepeatable routing",
    )
    q = dict(
        op="power_access",
        board=d["board"],
        routes=d["result"]["routes"],
        link=d["link"],
        repair=True,
        detail=True,
    )
    access = replay(exe, q, dst / "CAM")
    check(
        access["ok"]
        and access["key"] == a["key"]
        and access["routes"] == a["routes"]
        and access["board"] == a["board"],
        "probe replay",
    )
    cam_result = cam.verify(dst / "CAM", a["board"], a["routes"], lib)
    clearance = geometry(a["board"], a["routes"], lib)
    check(
        math.floor(min(v["spacing_headroom_um"] + 1e-8 for v in clearance.values()))
        == z["selected"]["trace_reserve_um"]
        >= 6,
        "spacing",
    )
    check(
        [x["orientation"] for x in c["screens"]] == ["primary", "reverse"],
        "missing orientation",
    )
    checks = []
    for x in c["screens"]:
        q = x["candidate"]
        check(
            q["routes"] == a["routes"] and q["link"] == spec["link"],
            "lost target or post-probe copper",
        )
        deck = deepcopy(q["board"])
        deck["coupled"][0]["pins"] = a["board"]["coupled"][0]["pins"]
        check(deck == a["board"], "changed copper")
        for key in ("audit", "refined_audit"):
            cold = replay(exe, q | dict(link=x[key]["link"]["conditions"]))
            check(
                cold["ok"]
                and cold["link"] == x[key]["link"]
                and cold["coupled"] == x[key]["coupled"],
                "cold replay",
            )
        numerical = direct(x)
        check(all(v["within"] for v in numerical), "independent impedance extrema")
        checks.append(
            compare_paths(x, lib) | dict(direct=numerical, mesh=x["selected"]["mesh"])
        )
    thermal = []
    for v in c["power"]:
        cond = v["conditions"]
        cold = replay(
            exe,
            dict(
                op="rail_audit", board=a["board"], routes=a["routes"], conditions=cond
            ),
        )
        check(
            cold["board"] == a["key"]
            and cold["converged"]
            and abs(cold["max_rise_k"] - v["audit"]["max_rise_k"]) < 1e-5,
            "rail replay",
        )
        (sample,) = cond["loads"]
        check(
            abs(
                cold["copper_w"]
                + sum(cond["watts"].values())
                - sample["voltage_v"] * sample["amps"]
            )
            <= 1e-7,
            "source/heat balance",
        )
        thermal.append(
            dict(name=v["name"], rise_k=cold["max_rise_k"], passed=cold["ok"])
        )
    check(thermal[0]["passed"] and not thermal[1]["passed"], "missing thermal outcomes")
    report = dict(
        history=before,
        selected=z["selected"],
        checks=checks,
        thermal=thermal,
        sensitivity=stress(a["board"], d["link"]),
        spacing=clearance,
        cam=cam_result,
        rejected=controls(exe, spec, original, c),
        acceptance=z["acceptance"],
        status=z["status"],
    )
    if args.wider:
        request = original | dict(
            options=dict(width_um=[156], pitch_um=[400, 380, 360])
        )
        alt = replay(exe, request)
        save(dst / "wide-request.json", request)
        save(dst / "wide.json", alt)
        check(
            alt["link_ok"] and alt["status"] == "stress_failed",
            "wide conditional screen",
        )
        board = alt["candidate"]["access"]["board"]
        routes = alt["candidate"]["access"]["routes"]
        check(board["line"] == 156 and routes != a["routes"], "wider route")
        report["wider"] = dict(
            selected=alt["selected"],
            rise_k=alt["rise_k"],
            status=alt["status"],
            headroom=geometry(board, routes, lib),
            paths=[compare_paths(x, lib) for x in alt["candidate"]["screens"]],
        )
    save(dst / "summary.json", report)
    print(
        json.dumps(
            dict(
                thermal=thermal, selected=z["selected"], faults=len(report["rejected"])
            )
        )
    )


if __name__ == "__main__":
    main()
