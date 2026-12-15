"""Rebuild the public USB board, audit the repaired contact map, heat and CAM.

Needs the same independent parser and SciPy environment as usb_repair_046.
No part of this offline assessment is a fabrication release or protocol test.
"""

import argparse
from copy import deepcopy
from itertools import product
import json
import math
from hashlib import sha256
from pathlib import Path

from usb_repair_046 import (
    cam,
    check,
    compare_paths,
    controls,
    direct,
    geometry,
    history,
    load,
    replay,
    save,
    stress,
)


def cooling(deck, profile, process):
    o = profile["outer_copper_um"]
    i = profile["inner_copper_um"]
    n = profile["vip_grid"]
    h, core, back = deck["dielectric"]
    check(deck["copper"] == [o, i, i, o] and h == back and core >= 80, "stack")
    check(sum(deck["copper"] + deck["dielectric"]) == 800, "nominal thickness")
    check(
        process["copper_um"] == deck["copper"]
        and process["dielectric_um"] == deck["dielectric"],
        "export stack",
    )
    (bridge,) = [p for p in deck["parts"] if p["id"] == "U1"]
    pad = bridge["package"]["lands"]["29"]
    check(bridge["bind"]["29"] == deck["ground"] == "GND", "EP ground")
    check(
        pad["mask"] == [3470, 3470]
        and pad["size"] == [3350, 3350]
        and pad["paste"] == [1200, 1200]
        and sorted(map(tuple, pad["paste_offsets"]))
        == list(product([-750, 750], repeat=2)),
        "altered mask or stencil",
    )
    expected = [
        (1000 * x - 500 * (n - 1), 1000 * y - 500 * (n - 1), 340, 300, 600)
        for x, y in product(range(n), repeat=2)
    ]
    check(sorted(map(tuple, pad["vip_um"])) == expected, "VIP geometry")
    barrels = [r for r in process["drill_table"] if r.get("component_terminal")]
    check(len(barrels) == n * n, "barrel count")
    check(
        process["mechanical_finish"]["component_vip"] == "filled_capped"
        and not process["mechanical_finish"]["qualified"]
        and process["mechanical_finish"]["routed_through"] == "tented_both_sides",
        "assembly class",
    )
    points = sorted(tuple(cam.trans(bridge, x, y)) for x, y, *_ in expected)
    check(points == sorted(tuple(r["hole"]["at"]) for r in barrels), "drill centres")
    for r in barrels:
        u = r["hole"]
        check(
            r["component_terminal"] == "U1.29"
            and r["assembly"] == r["finish"] == "filled_capped"
            and u["filled"]
            and u["capped"]
            and u["vip"]
            and u["drill"] == "through"
            and [u[k] for k in ("first", "last", "tool", "finished", "plate", "land")]
            == [1, 4, 340, 300, 20, 600],
            "component barrel",
        )
    # A positive intersection with stencil openings rules out open plated holes.
    overlap = sum(
        any(
            math.hypot(max(0, abs(x - xc) - 600), max(0, abs(y - yc) - 600)) < tool / 2
            for xc, yc in pad["paste_offsets"]
        )
        for x, y, tool, *_ in expected
    )
    return dict(
        count=n * n,
        hole_stencil_overlaps=overlap,
        filled_capped_required=True,
        fabricator_qualified=False,
    )


def heat(exe, c, v, pitch, refinement, voltage, current):
    a = c["access"]
    cond = v["conditions"]
    (sample,) = cond["loads"]
    check(
        sample["source"] == ["J1.2", "J1.1"]
        and sample["sink"] == ["U1.7", "U1.29"]
        and set(cond["watts"]) == {"U1.29"}
        and sample["voltage_v"] == voltage
        and math.isclose(sample["amps"], current),
        "load",
    )
    check(
        cond["ambient_c"] == 45
        and cond["h_w_m2k"] == 10
        and cond["max_rise_c"] == 30
        and cond["max_drop_fraction"] == 0.03
        and cond["pitch_um"] == pitch
        and cond["plane_refinement"] == refinement
        and cond["heat_model"] == "slices",
        "relaxed condition",
    )
    cold = replay(
        exe,
        dict(op="rail_audit", board=a["board"], routes=a["routes"], conditions=cond),
    )
    check(
        cold["board"] == a["key"] == v["audit"]["board"]
        and v["screened"]
        and cold["converged"]
        and cold["ok"]
        and cold["max_rise_k"] <= 30
        and abs(cold["max_rise_k"] - v["audit"]["max_rise_k"]) < 1e-5,
        "rail replay",
    )
    residual = cold["copper_w"] + sum(cond["watts"].values()) - current * voltage
    check(abs(residual) <= 1e-7, "heat/power mismatch")
    return dict(
        pitch_um=pitch,
        plane_refinement=refinement,
        watts=current * voltage,
        rise_k=cold["max_rise_k"],
        residual_w=residual,
        terminals=cold["terminals"],
    )


def conflicts(exe, spec, result, process):
    c = result["candidate"]
    rejected = controls(exe, spec, dict(op="usb_repair", design=spec, detail=True), c)
    for key, value in [
        ("vip_grid", 0),
        ("vip_grid", 4),
        ("inner_copper_um", 105),
        ("outer_copper_um", 17),
        ("approved", True),
    ]:
        q = deepcopy(c["source"])
        q["launch"]["thermal"][key] = value
        check(replay(exe, q).get("error"), (key, value))
        rejected[f"{key}={value}"] = "rejected"
    for label, v in (
        ("budget", spec | {"budget": 62501}),
        ("already_modified", c["source"]),
    ):
        check(
            replay(
                exe, dict(op="usb_repair", design=v, options={"thermal_repair": True})
            ).get("error"),
            label,
        )
        rejected[label + "_cooling"] = "rejected"
    for key in ["finish", "capped", "hole_offset", "foil", "stencil"]:
        p = deepcopy(process)
        d = deepcopy(c["access"]["board"])
        r = next(r for r in p["drill_table"] if r.get("component_terminal"))
        if key == "finish":
            r["finish"] = "tented_both_sides"
        if key == "capped":
            r["hole"]["capped"] = False
        if key == "hole_offset":
            r["hole"]["at"][1] += 20
        if key == "foil":
            d["copper"][1] -= 1
        if key == "stencil":
            next(x for x in d["parts"] if x["id"] == "U1")["package"]["lands"]["29"][
                "paste"
            ][0] -= 10
        try:
            cooling(d, c["source"]["launch"]["thermal"], p)
        except (AssertionError, ValueError, RuntimeError):
            rejected[key] = "rejected"
        else:
            raise ValueError("cold check accepted " + key)
    return rejected


def check_cost(z, spec):
    t = z["thermal"]
    rows = [z["baseline"], *z["history"], *t["history"]]
    tries = [v for row in rows for v in row.get("trials", [])]
    cost = z["search_cost"]
    check(
        z["trials"] == len(z["history"]) <= 4
        and t["trials"] == len(t["history"]) <= 3
        and cost["route_jobs"] == sum("route_us" in r for r in rows)
        and cost["route_us"] == sum(r.get("route_us", 0) for r in rows)
        and cost["layout_attempts"] == len(tries)
        and cost["expanded"] == sum(x.get("expanded", 0) for x in tries)
        and cost["placement_trials"] == sum(x.get("placement_trials", 0) for x in tries)
        and cost["budget_per_route"] == spec["budget"]
        and cost["estimator_calls"]
        == z["planning_field_calls"]
        + sum(r.get("field_calls", 0) for r in t["history"]),
        "unreported search",
    )
    check(
        all(not row["ok"] and row["reason"] for row in t["history"][:-1]),
        "failure records",
    )
    check(
        all(not row["link_ok"] and row["reason"] for row in z["history"][:-1]),
        "link failures",
    )
    check(
        t["history"][-1]["ok"] and t["history"][-1]["min_margin_ohm"] >= 1.0,
        "numeric headroom",
    )


def foreign(routes, board):
    planes = set(board["planes"].values())
    check(planes == {"GND"}, "geometry sample stack")
    return {
        (r["net"], *h["at"]): h
        for r in routes
        if r["net"] not in planes
        for h in r["vias"]
    }


def paired_cam(exe, c, dst, before):
    # Board.key describes the deck and placement, not all routed annular data.
    pilot = replay(
        exe,
        dict(
            op="power_access",
            board=before["board"],
            routes=before["result"]["routes"],
            link=before["link"],
            detail=True,
            repair=True,
        ),
        dst / "nominal-CAM",
    )
    check(pilot["ok"] and pilot["board"] == c["access"]["board"], "pilot DFT")
    save(dst / "nominal-access.json", pilot)
    a, b = (load(dst / p / "manifest.json") for p in ("nominal-CAM", "CAM"))
    changes = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
    check(changes == ["L2.gbr", "process.json"], "unexpected film change")
    checks = {}
    for key, data, folder in [
        ("nominal", pilot, "nominal-CAM"),
        ("corrected", c["access"], "CAM"),
    ]:
        copper = json.dumps(
            data["routes"], sort_keys=True, separators=(",", ":")
        ).encode()
        manifest = (dst / folder / "manifest.json").read_bytes()
        checks[key] = dict(
            key=data["key"],
            routes_json_sha256=sha256(copper).hexdigest(),
            manifest_sha256=sha256(manifest).hexdigest(),
            l2_sha256=json.loads(manifest)["L2.gbr"],
        )
    check(
        checks["nominal"]["routes_json_sha256"]
        != checks["corrected"]["routes_json_sha256"],
        "annular routing hash collision",
    )
    return checks


def sensitivities(exe, c):
    # Reuse only the physical board and the loads. For each alternate condition
    # enforce energy accounting anew. A failed pressure test remains visible.
    ans = []
    a = c["access"]
    for model, h in [("point", 10), ("slices", 7)]:
        q = deepcopy(c["power"][1]["conditions"])
        q.update(heat_model=model, h_w_m2k=h)
        (load,) = q["loads"]
        gross = load["voltage_v"] * load["amps"]
        w = gross
        steps = []
        for _ in range(5):
            q["watts"] = {"U1.29": w}
            y = replay(
                exe,
                dict(
                    op="rail_audit", board=a["board"], routes=a["routes"], conditions=q
                ),
            )
            check(y["converged"] and y["board"] == a["key"], "stress solve")
            residual = w + y["copper_w"] - gross
            steps.append(dict(heat_w=w, error_w=residual))
            if abs(residual) <= 1e-7:
                break
            w = gross - y["copper_w"]
        check(abs(residual) <= 1e-7, "stress balance")
        ans.append(
            dict(conditions=q, passed=y["ok"], rise_k=y["max_rise_k"], steps=steps)
        )
    return ans


def annulus(exe, c, process, dst):
    # Compare a new physical route with enlarged clearances against the exact
    # same editable source submitted with that operation explicitly disabled.
    pilot = deepcopy(c["source"])
    pilot["launch"]["thermal"]["antipad_reserve"] = False
    before = replay(exe, pilot)
    save(dst / "nominal-source.json", pilot)
    save(dst / "nominal-design.json", before)
    now = c["design"]
    check(now["board"] == before["board"], "implant edits changed a footprint")
    report = now["cooling"]["plane"]
    check(report["etch_um"] == 1 and report["gap_um"] == 150, "process conditions")
    check(
        report["before_revision"] == before["result"]["revision"]
        and report["revision"]
        == now["result"]["revision"]
        != report["before_revision"],
        "stale copper identity",
    )
    old = deepcopy(before["result"]["routes"])
    nominal = foreign(old, now["board"])
    updated = foreign(c["access"]["routes"], now["board"])
    check(
        nominal.keys() == updated.keys() and len(nominal) == len(report["edits"]) > 0,
        "missing antipad records",
    )
    holes = {tuple(r["hole"]["at"]): r["hole"] for r in process["drill_table"]}
    for e in report["edits"]:
        key = (e["net"], *e["at"])
        v, h = nominal[key], updated[key]
        check(
            v["anti"] == e["from"] == 900 and h["anti"] == e["to"] == 904,
            "antipad sensitivity",
        )
        for o, tag in [(v, "before_um"), (h, "after_um")]:
            check(
                (o["anti"] - o["land"]) / 2 - 2 * report["etch_um"] - report["gap_um"]
                == e[tag],
                "etch margin",
            )
        check(holes[tuple(e["at"])] == h, "drill table differs from electrical")
        v["anti"] = h["anti"]
    check(old == now["result"]["routes"], "undeclared route difference")
    return dict(
        copper_identity=paired_cam(exe, c, dst, before),
        count=len(nominal),
        nominal_gap_um=150,
        after_um=152,
        etch_margin_before_um=-2,
        etch_margin_after_um=0,
        old_revision=report["before_revision"],
        new_revision=report["revision"],
    )


def validate(exe, root, dst, spec, z):
    check(
        z["ok"]
        and z["status"] == "conditional_screen"
        and z["acceptance"] == "unknown"
        and not any(z[k] for k in ("measured", "qualified", "protocol")),
        "authority",
    )
    old = z["thermal"]["prior"]
    check(
        old["status"] == "stress_failed"
        and old["rise_k"] > 30
        and old["power"][0]["screened"]
        and not old["power"][1]["screened"]
        and old["power"][1]["audit"]["board"] == old["key"],
        "lost original stress",
    )
    check_cost(z, spec)
    c = z["candidate"]
    for tag in ("source", "design", "access"):
        save(dst / (tag + ".json"), c[tag])
    d, a = c["design"], c["access"]
    lib = load(root / "library/hdi/index.json")["entries"] | load(
        root / "library/hdi/parts23.json"
    )
    previous = history(exe, root, lib, z["baseline"])
    s = z["selected"]
    check(
        c["source"]
        == spec
        | dict(
            line_um=s["line_um"],
            pitch_um=s["pitch_um"],
            detail=True,
            launch=spec["launch"]
            | dict(
                outer_um=s["outer_um"],
                fold_reserve_um=s["fold_reserve_um"],
                thermal=s["thermal"],
            ),
        ),
        "changed conditions",
    )
    check(c["source"] == z["thermal"]["history"][-1]["source"], "plan mismatched")
    fresh = replay(exe, c["source"])
    check(
        all(
            fresh[k] == d[k]
            for k in ("board", "bom", "nets", "nc", "electrical", "link")
        )
        and fresh["result"]["routes"] == d["result"]["routes"],
        "deterministic replay",
    )
    req = dict(
        op="power_access",
        board=fresh["board"],
        routes=fresh["result"]["routes"],
        link=fresh["link"],
        detail=True,
        repair=True,
    )
    access = replay(exe, req, dst / "CAM")
    check(
        access["ok"] and all(access[k] == a[k] for k in ("board", "routes", "key")),
        "probe copper",
    )
    process = load(dst / "CAM/process.json")
    ep = cooling(a["board"], s["thermal"], process)
    cam_result = cam.verify(dst / "CAM", a["board"], a["routes"], lib)
    gap = geometry(a["board"], a["routes"], lib)
    check(
        math.floor(min(v["spacing_headroom_um"] + 1e-8 for v in gap.values()))
        == s["trace_reserve_um"]
        >= 6,
        "spacing",
    )
    check(
        [x["orientation"] for x in c["screens"]] == ["primary", "reverse"], "contacts"
    )
    checks = []
    for x in c["screens"]:
        q = x["candidate"]
        check(q["routes"] == a["routes"] and q["link"] == spec["link"], "link copper")
        deck = deepcopy(q["board"])
        deck["coupled"][0]["pins"] = a["board"]["coupled"][0]["pins"]
        check(deck == a["board"], "deck")
        for key in ("audit", "refined_audit"):
            cold = replay(exe, q | dict(link=x[key]["link"]["conditions"]))
            check(
                cold["ok"]
                and cold["link"] == x[key]["link"]
                and cold["coupled"] == x[key]["coupled"],
                "cold link",
            )
        numerical = direct(x)
        check(all(v["within"] for v in numerical), "independent impedance extrema")
        checks.append(
            compare_paths(x, lib) | dict(direct=numerical, mesh=x["selected"]["mesh"])
        )
    typ = d["electrical"]["bridge_and_pullup_typ_ma"] * 0.001
    hi = spec["vbus_v"][1]
    limit = spec["max_ma"] * 0.001
    cases = [
        heat(exe, c, c["power"][0], 500, 4, sum(spec["vbus_v"]) / 2, typ),
        heat(exe, c, c["power"][1], 500, 4, hi, limit),
        heat(exe, c, c["fine_stress"], 250, 2, hi, limit),
    ]
    delta = abs(cases[-2]["rise_k"] - cases[-1]["rise_k"])
    check(
        delta <= 3 and abs(delta - z["thermal"]["history"][-1]["grid_change_k"]) < 2e-5,
        "grid agreement",
    )
    return dict(
        history=previous,
        prior_rise_k=old["rise_k"],
        selected=s,
        key=a["key"],
        checks=checks,
        thermal=cases,
        extra_thermal=sensitivities(exe, c),
        grid_delta_k=delta,
        ep=ep,
        annulus=annulus(exe, c, process, dst),
        sensitivity=stress(a["board"], d["link"]),
        spacing=gap,
        cam=cam_result,
        rejected=conflicts(exe, spec, z, process),
        search_cost=z["search_cost"],
        status=z["status"],
        acceptance=z["acceptance"],
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--exe", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    a = p.parse_args()
    exe, dst, root = a.exe.resolve(), a.out.resolve(), a.root.resolve()
    dst.mkdir(parents=True, exist_ok=False)
    brief = load(root / "examples/acceptance/usb-margin.json")
    spec = replay(exe, brief | dict(stage="compile", detail=True))["spec"]
    check(spec == load(root / "examples/acceptance/usb-return.json"), "public input")
    request = dict(
        op="usb_repair", design=brief, detail=True, options=dict(thermal_repair=True)
    )
    save(dst / "request.json", request)
    z = replay(exe, request)
    save(dst / "result.json", z)
    summary = validate(exe, root, dst, spec, z)
    save(dst / "summary.json", summary)
    print(
        json.dumps(
            dict(
                rise_k=z["rise_k"],
                faults=len(summary["rejected"]),
                status=z["status"],
                accepted=False,
            )
        )
    )


if __name__ == "__main__":
    main()
