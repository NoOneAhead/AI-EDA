"""Rebuild the public mixed-link and Type-C designs, retaining the marginal historical candidate.
Use the repository root as cwd. For deterministic local comparisons, SciPy and GEOS are independent of Rust.
"""

import argparse
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import time

os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"
from shapely import Point, LineString, box
import cam_022 as cam
from section_reference import reference


def check(ok, msg):
    if not ok:
        raise AssertionError(msg)


def load(path):
    return json.loads(Path(path).read_bytes())


def save(path, o):
    path.write_text(
        json.dumps(o, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8"
    )


def execute(exe, q, out=None):
    args = [str(exe), "hdi", "-"]
    if out:
        args += ["--out", str(out)]
    p = subprocess.run(
        args, input=json.dumps(q).encode(), capture_output=True, check=False
    )
    v = json.loads(p.stdout)
    if p.returncode != 0 or "error" in v:
        raise ValueError(v)
    return v


def widths(b):
    return {
        k: b.get("rules", {}).get("pair_width_um", {}).get(pair["nets"][0], b["line"])
        for pair in b["coupled"]
        for k in pair["nets"]
    }


def inventory(board, routes, lib):
    n = len(board["copper"])
    ws = widths(board)
    for p in board["parts"]:
        pkg = p.get("package") or lib[p["mpn"]]
        face = n if p.get("bottom") else 1
        for pin, _, role, (x, y), group in pkg["sites"]:
            if role == "missing":
                continue
            a = pkg["lands"][group]
            label = p["id"] + "." + pin
            net = p["bind"].get(pin, "!" + label)
            center = cam.trans(p, x, y)
            pads = [(x, y, *a["size"], a["rect"])]
            pads.extend(
                (x + dx, y + dy, w, h, True)
                for dx, dy, w, h in a.get("extra_copper_um", [])
            )
            for px, py, w, h, rect in pads:
                r, t = cam.trans(p, px, py)
                if p["rot"] % 180:
                    w, h = h, w
                yield (
                    net,
                    face,
                    box(r - w / 2, t - h / 2, r + w / 2, t + h / 2)
                    if rect
                    else Point(r, t),
                    0 if rect else w / 2,
                    label,
                )
            for other in set((1, n)) - {face}:
                if a.get("pth_um"):
                    yield net, other, Point(center), a["size"][0] / 2, label
                for dx, dy, _, _, diam in a.get("vip_um", []):
                    yield (
                        net,
                        other,
                        Point(cam.trans(p, x + dx, y + dy)),
                        diam / 2,
                        label,
                    )
    for r in routes:
        net = r["net"]
        if r.get("probe"):
            at, layer = r["probe"]
            yield net, layer, Point(at), 250, "probe"
        for i, v in enumerate(r.get("vias", [])):
            for layer in set((1, n)).intersection(range(v["first"], v["last"] + 1)):
                yield net, layer, Point(v["at"]), v["land"] / 2, f"via{i}"
        default = ws.get(net, board.get("rules", {}).get("width_um", {}).get(net, board["line"]))
        for i, (a, z, layer) in enumerate(r["lines"]):
            w = r.get("width_um", {}).get(str(i), default)
            yield net, layer, LineString((a, z)), w / 2, f"trace{i}"


def geometry(board, routes, lib):
    shapes = list(inventory(board, routes, lib))
    ws = widths(board)
    policy = lib[board["process"]]
    etch = policy["etch"]
    clearance = board.get("rules", {}).get("clearance", {})
    rows = {}
    for net, layer, segment, radius, idx in shapes:
        if net not in ws or not isinstance(segment, LineString):
            continue
        check(ws[net] - 2 * etch >= policy["min_line"], "etch width")
        for k, other_layer, feature, r, label in shapes:
            if layer != other_layer or k == net:
                continue
            gap = segment.distance(feature) - radius - r
            rule = max(board["gap"], clearance.get(net, 0), clearance.get(k, 0))
            check(
                gap + 1e-9 >= rule and gap - 2 * etch + 1e-9 >= policy["min_gap"],
                (net, k, gap, idx, label),
            )
            if net not in rows or gap < rows[net]["gap_um"]:
                rows[net] = dict(
                    layer=layer,
                    trace=idx,
                    other=k,
                    feature=label,
                    width_um=ws[net],
                    gap_um=gap,
                    spacing_headroom_um=gap - rule,
                    etched_min_gap_um=gap - 2 * etch,
                )
    check(set(rows) == set(ws), "missing rail")
    return rows


@lru_cache(maxsize=64)
def independently(width, h, t, er, gap, step):
    q = dict(width_um=width, height_um=h, copper_um=t, er=er, gap_um=gap)
    return reference(q, step)


def direct(v, coarse_only=False):
    # Select the worst two actual trunk sections for each physical pair.
    # Reconstruct dielectric and etch from the immutable corner definitions.
    c = v["candidate"]
    b = c["board"]
    audit = v["audit"] if coarse_only else v["refined_audit"]
    steps = [2.0, 1.0, 0.75]
    rows = []
    for pair in audit["link"]["pairs"]:
        k = pair["nets"][0]
        target = (
            c["link"]
            .get("pair_ohm", {})
            .get(k, [c["link"]["min_ohm"], c["link"]["max_ohm"]])
        )
        samples = sorted(
            (
                (s["diff_ohm"], p["index"], s)
                for p in pair["corners"]
                for s in p["full_trunk"]["sections"]
            ),
            key=lambda x: x[0],
        )
        for z, i, s in (samples[0], samples[-1]):
            j = s["layer"] - 1
            ref = s["reference_layer"] - 1
            check(abs(ref - j) == 1, "adjacent reference required for direct solver")
            x = c["link"]["corners"][i]
            t = b["copper"][j]
            h = b["dielectric"][min(j, ref)] * x["dielectric_scale"]
            w = widths(b)[k] - 2 * x["etch_um"]
            gap = s["pitch_um"] - w if s["pitch_um"] else 0
            check(
                s["section"]["width_um"] == w and s["section"].get("gap_um", 0) == gap,
                "width or pitch lost",
            )
            exact = [independently(w, h, t, x["er"], gap, mesh) for mesh in steps]
            rows.append(
                dict(
                    net=k,
                    goal=target,
                    corner=i,
                    layer=j + 1,
                    width_um=w,
                    er=x["er"],
                    height_um=h,
                    copper_um=t,
                    gap_um=gap or None,
                    mode="odd" if gap else "twice_isolated",
                    rust_ohm=z,
                    near_step_um=steps,
                    direct_ohm=exact,
                    last_delta_ohm=abs(exact[2] - exact[1]),
                    last_absolute_difference_ohm=abs(exact[2] - z),
                    within=all(target[0] <= r <= target[1] for r in exact),
                )
            )
    return rows


def integrity(base, new):
    check(base["link"] == new["link"], "spec mutated")
    old, now = base["board"], new["board"]
    check(sum(old["dielectric"]) == sum(now["dielectric"]), "stack thickness changed")
    check(old["parts"] == now["parts"], "part or pose changed")
    allowed = deepcopy(now)
    allowed["dielectric"] = old["dielectric"]
    for p, q in zip(allowed["coupled"], old["coupled"]):
        check(p["pitch"] >= q["pitch"], "pitch reduction")
        p["pitch"] = q["pitch"]
    selected = allowed["rules"].pop("pair_width_um", {})
    if "pair_width_um" in old["rules"]:
        preset = old["rules"]["pair_width_um"]
        check(all(selected.get(k)==w for k,w in preset.items()), "preset width changed")
        allowed["rules"]["pair_width_um"] = preset
    check(set(selected) <= {p["nets"][0] for p in old["coupled"]}, "unexpected pair width")
    check(old == allowed, "process constraint changed")
    names = widths(now)
    check(len(base["routes"]) == len(new["routes"]), "lost route")
    for a, z in zip(base["routes"], new["routes"], strict=True):
        check(
            a["net"] == z["net"] and a["vias"] == z["vias"],
            "moved vias or permuted route",
        )
        if a["net"] not in names or names[a["net"]] == widths(old).get(a["net"],old["line"]):
            check(a == z, "unrelated copper changed")


def recheck(exe, out, q, v, lib):
    check(
        v.get("ok") and v["changed"] and not v["source_ok"] and not v["qualified"],
        v.get("history"),
    )
    c = v["candidate"]
    integrity(q, c)
    cold = execute(exe, c)
    check(cold == v["audit"] and cold["ok"], "cold candidate mismatch")
    fine = deepcopy(c)
    fine["link"] = v["refined_audit"]["link"]["conditions"]
    check(
        all(
            {k: v for k, v in a.items() if k != "mesh_um"}
            == {k: v for k, v in z.items() if k != "mesh_um"}
            for a, z in zip(c["link"]["corners"], fine["link"]["corners"], strict=True)
        ),
        "corner drift",
    )
    check(execute(exe, fine) == v["refined_audit"], "cold fine mismatch")
    check(v["selected"]["mesh"]["margin_after_delta_ohm"] >= 0, "mesh margin")
    direct_rows = direct(v)
    check(all(r["within"] for r in direct_rows), direct_rows)
    access = execute(exe, dict(c, op="power_access", repair=True), out / "CAM")
    save(out / "access.json", access)
    readback = None
    if access["ok"]:
        check(access["cam"], "CAM missing")
        readback = cam.verify(out / "CAM", access["board"], access["routes"], lib)
        check(
            execute(exe, dict(c, board=access["board"], routes=access["routes"]))["ok"],
            "post-DFT link lost",
        )
    else:
        check(
            not (out / "CAM").exists() and access["missing"], "failed access hid output"
        )
    return dict(
        selected=v["selected"],
        geometry=geometry(c["board"], c["routes"], lib),
        access=dict(
            ok=access["ok"], missing=access["missing"], contacts=len(access["contacts"])
        ),
        cam=readback,
        sparse=direct_rows,
        full_trunk=cold["link"]["metrics"]["full_trunk"],
    )


def faults(exe, base, v):
    rejected = {}

    def refuse(title, test):
        try:
            d = execute(exe, test)
        except ValueError as why:
            rejected[title] = str(why)[:230]
        else:
            check(
                d.get("ok") is False and "candidate" not in d, ("not rejected", title)
            )
            rejected[title] = d.get("history", d.get("link", {}).get("metrics", {}))

    c = v["candidate"]
    b = c["board"]
    pair = next(p for p in b["coupled"] if p["nets"][0] in b["rules"]["pair_width_um"])
    p, n = pair["nets"]
    for title, key, w in [
        ("negative_key", n, b["line"] + 10),
        ("odd", p, b["line"] + 1),
        ("shrink", p, b["line"] - 2),
        ("spacing", p, pair["pitch"] - b["gap"] + 2),
        ("unknown", "NONET", b["line"]),
    ]:
        test = deepcopy(c)
        test["board"]["rules"]["pair_width_um"] = {key: w}
        refuse(title, test)
    test = deepcopy(c)
    test["board"]["rules"].pop("pair_width_um")
    refuse("drop_width", test)
    test = deepcopy(c)
    test["board"]["rules"]["width_um"] = {p: b["line"]}
    test["board"]["rules"]["power"] = {}
    refuse("power_conflict", test)
    test = deepcopy(c)
    next(r for r in test["routes"] if r["net"] == p)["width_um"] = {"0": b["line"]}
    refuse("segment_override", test)
    test = deepcopy(c)
    next(r for r in test["routes"] if r["net"] == n)["lines"].pop()
    refuse("missing_rail_or_tap", test)
    test = deepcopy(c)
    next(a for a in test["board"]["coupled"] if a["nets"][0] == p)["pitch"] += 2
    refuse("pitch_only", test)
    test = deepcopy(base)
    test["link"]["full_trunk"] = False
    refuse("trunk_downgrade", test)
    test = deepcopy(base)
    test["board"]["locked"] = [n]
    refuse("locked_negative_rail", test)
    for opt in (
        {"trials": 0},
        {"trials": 9},
        {"unknown": True},
        {"stack": False, "pitch": False, "width": False},
    ):
        refuse(str(opt), dict(base, options=opt))
    return rejected


def build(exe, origin, name):
    if name.startswith("usb_"):
        req = load("examples/acceptance/usb-return.json")
        req["detail"] = True
        if name == "usb_original":
            req["launch"]["outer_um"] = 80
        d = execute(origin, req)
        src = dict(
            op="link_optimize",
            board=d["board"],
            routes=d["result"]["routes"],
            link=d["link"],
            detail=True,
        )
    else:
        req = load("examples/acceptance/integrated.json")
        req.update(detail=True, usb_port=name)
        if exe == origin:
            req.update(link_optimize=True)
        d = execute(origin, req)
        check(
            d["routed"] and not d["ok"] and not d["link_ok"] and d["holds"],
            "source blockers absent",
        )
        src = dict(
            op="link_optimize",
            board=d["solution"]["board"],
            routes=d["solution"]["routes"],
            link=d["candidate"]["link"],
            detail=True,
        )
    opt = execute(exe, src)
    if req.get("link_optimize"):
        check(d["optimization"] == opt, "nested and standalone disagreement")
    return src, opt


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument(
        "--source-exe",
        type=Path,
        help="Optional legacy executable to synthesize inputs when testing an isolated verifier.",
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--extra",
        action="store_true",
        help="Include alternate USB host footprint and full 75 um study.",
    )
    args = parser.parse_args()
    exe = args.exe.resolve()
    origin = (args.source_exe or exe).resolve()
    lib = load("library/hdi/index.json")["entries"] | load("library/hdi/parts23.json")
    report = dict(
        qualified=False,
        measured=False,
        engine=sha256(exe.read_bytes()).hexdigest(),
        origin=sha256(origin.read_bytes()).hexdigest(),
        cases={},
        scope="Public geometry and sampled 2D cross-section screens. No physical or protocol qualification.",
    )
    for name in ["usb_original", "micro_b"] + (
        ["micro_ab", "usb_historical"] if args.extra else []
    ):
        started = time.monotonic()
        root = args.out / name
        root.mkdir(parents=True, exist_ok=False)
        src, v = build(exe, origin, name)
        save(root / "source.json", src)
        save(root / "result.json", v)
        result = recheck(exe, root, src, v, lib)
        if name == "micro_b":
            result["rejected"] = faults(exe, src, v)
        if name == "usb_original":
            historical = load("examples/acceptance/usb-return.json")
            old = execute(origin, dict(historical, detail=True))
            q = dict(
                op="check",
                board=old["board"],
                routes=old["result"]["routes"],
                link=old["link"],
                detail=True,
            )
            coarse = execute(exe, q)
            evidence = direct(dict(candidate=q, audit=coarse), True)
            check(
                coarse["ok"] and not all(r["within"] for r in evidence),
                "historical independent disagreement not reproduced",
            )
            result["historical"] = evidence
            save(
                root / "historical.json",
                dict(candidate=q, audit=coarse, sparse=evidence),
            )
        result["seconds"] = time.monotonic() - started
        report["cases"][name] = result
        save(args.out / "summary.json", report)
        print(name, result["selected"]["plan"], result["access"], flush=True)


if __name__ == "__main__":
    main()
