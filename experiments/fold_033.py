"""USB public request to fresh placement, artwork, return copper and strict checks."""

import json
import math
import os
import subprocess
from pathlib import Path
from shapely import Point, LineString, box, union_all, get_parts
from cam_022 import parse_drill, parse_gerber, verify
from common_024 import EXE, deepcopy, read, run, save, sha
from library_023 import entries
from link_032 import alternating

SRC = Path("examples/acceptance/usb.json")
OUT = Path(os.getenv("FOLD_OUT", "build/s33/link/study"))


def case(tag, h=None):
    q = read(SRC)
    q["detail"] = True
    if h:
        q["launch"] = dict(via_pitch_um=1000, outer_um=h)
        q["link"]["full_trunk"] = True
    folder = OUT / tag
    save(folder / "query.json", q)
    v = run(q, folder / "cam")
    save(folder / "candidate.json", v)
    print(
        tag,
        v["ok"],
        [t["connected"] for t in v["trials"]],
        v["link_metrics"],
        flush=True,
    )
    assert not v["qualified"] and not v["measured"] and v["acceptance"] == "unknown"
    assert (folder / "cam").exists() == v["ok"]
    assert v["board"]["coupled"][0]["max_stub_um"] == q["max_stub_um"]
    assert all(t["expanded"] <= q["budget"] * v["net_count"] for t in v["trials"])
    if h:
        assert sum(v["board"]["dielectric"]) + sum(v["board"]["copper"]) == 800
        assert v["board"]["through_um"] == [340, 300, 600]
        assert v["board"]["min_finished_um"] == 250
    return v


def back_reference(folder, v):
    # The public bridge exits in Y. Recover actual artwork using the two
    # signal barrels and their drill ordinals, then clip the inner shadow.
    d = v["board"]
    pair = v["result"]["link"]["pairs"][0]
    a, z = pair["transitions"]
    assert a["p_um"][0] == z["p_um"][0] and a["n_um"][0] == z["n_um"][0]
    drills = {
        (x, y)
        for kind, lo, hi, x, y, t in parse_drill(folder / "PTH_L1-L4.drl")
        if kind == "PTH" and lo == 1 and hi == 4 and t == d["through_um"][0]
    }
    for end in [a, z]:
        assert all(tuple(end[k]) in drills for k in ["p_um", "n_um", "return_um"])
    traces = list(parse_gerber(folder / "L4.gbr"))
    for k in ["p_um", "n_um"]:
        assert any(
            not clear and tool[1] == d["line"] and {p, q} == {tuple(a[k]), tuple(z[k])}
            for clear, tool, p, q in traces
        )
    x1, x2 = sorted((a["p_um"][0], a["n_um"][0]))
    y1, y2 = sorted((a["p_um"][1], z["p_um"][1]))
    witness = next(
        x
        for x in pair["corners"][0]["full_trunk"]["references"]
        if x["signal_layer"] == 4
    )
    assert witness["kind"] == "local_ground" and witness["reference_layer"] == 3
    assert x2 - x1 == witness["pitch_um"]
    margin = 8 * d["dielectric"][-1]
    edge = witness["launch_exclusion_each_um"]
    assert edge <= max(a["antipads_um"]) / 2 + d["line"] / 2 + 2 * max(
        abs(x["etch_um"]) for x in v["link"]["corners"]
    )
    shadow = box(x1 - margin, y1 + edge, x2 + margin, y2 - edge)
    assert y2 - y1 - 2 * edge == witness["verified_interior_um"] > 0
    max_edge = max(x["etch_um"] for x in v["link"]["corners"])
    strips = []
    for clear, tool, p, q in parse_gerber(folder / "L3.gbr"):
        assert not clear
        if q is not None:
            strips.append(LineString([p, q]).buffer(tool[1] / 2 - max_edge))

    def covered(geometry):
        return any(
            m.covers(shadow)
            and m.covers(Point(a["return_um"]))
            and m.covers(Point(z["return_um"]))
            for m in get_parts(union_all(geometry))
        )

    assert covered(strips)
    kill = min(
        range(len(strips)), key=lambda i: strips[i].centroid.distance(shadow.centroid)
    )
    assert not covered(strips[:kill] + strips[kill + 1 :])
    return dict(
        witness=witness,
        projection_area_um2=shadow.area,
        etched=True,
        removed_strip_rejected=True,
    )


def mesh(v):
    d, r = v["board"], v["result"]
    pair = r["link"]["pairs"][0]
    lengths = []
    for net, stubs in zip(pair["nets"], pair["stubs"], strict=True):
        rail = next(x for x in r["routes"] if x["net"] == net)
        line = sum(math.dist(a, z) for a, z, _ in rail["lines"])
        lengths.append(line - sum(x["length_um"] for x in stubs))
    rows = []
    for point, x in zip(pair["corners"], v["link"]["corners"], strict=True):
        strict = point["full_trunk"]
        assert strict["ok"]
        barrel = 2 * (sum(d["copper"]) + sum(d["dielectric"]) * x["dielectric_scale"])
        time = [barrel * 1e6 * math.sqrt(x["er"]) / 299792458] * 2
        estimate = [0.0, 0.0]
        for s in strict["sections"]:
            assert s["field_residual_inf"] < 1e-6
            for j in (0, 1):
                time[j] += 1e6 * s["delay_s_m"] * s["length_um"][j]
                estimate[j] += s["length_um"][j]
            q = dict(s["section"], mesh_um=s["mesh_um"] / 2)
            e = subprocess.run(
                [str(EXE), "field", json.dumps(q)],
                capture_output=True,
                check=True,
                timeout=120,
            )
            finer = json.loads(e.stdout)["metrics"]
            z = finer["diff_ohm"] if s["pitch_um"] else 2 * finer["z_ohm"]
            rows.append([point["index"], s["layer"], s["pitch_um"], s["diff_ohm"], z])
            assert v["link"]["min_ohm"] <= z <= v["link"]["max_ohm"]
        assert all(
            math.isclose(a, z, abs_tol=1e-8)
            for a, z in zip(time, strict["delay_ps"], strict=True)
        )
        assert all(abs(a - z) < 2 for a, z in zip(estimate, lengths, strict=True))
    return dict(
        mesh=rows, max_relative_change=max(abs(row[-1] / row[-2] - 1) for row in rows)
    )


def faults(v):
    q = dict(
        op="check",
        board=v["board"],
        routes=v["result"]["routes"],
        link=v["link"],
        detail=True,
    )
    assert run(q)["ok"]
    failures = {}
    for name in ["mid_strip", "header", "no_shield", "return", "branch", "delay"]:
        request = deepcopy(q)
        g = next(x for x in request["routes"] if x["net"] == "GND")
        runs = [s for s in g["lines"] if s[2] == 3]
        if name == "mid_strip":
            g["lines"].remove(runs[len(runs) // 2])
        elif name == "header":
            g["lines"].remove(runs[-1])
        elif name == "no_shield":
            g["lines"] = [s for s in g["lines"] if s[2] != 3]
        elif name == "return":
            at = v["result"]["link"]["pairs"][0]["transitions"][0]["return_um"]
            g["vias"] = [x for x in g["vias"] if x["at"] != at]
        elif name == "branch":
            p = next(x for x in request["routes"] if x["net"] == "DP")
            at = v["result"]["link"]["pairs"][0]["stubs"][0][0]["at_um"]
            p["lines"] = [s for s in p["lines"] if at not in s[:2]]
        else:
            request["link"]["max_delay_ps"] = 50
        r = run(request, strict=False)
        assert not r.get("ok", False), name
        if name in ["mid_strip", "header", "no_shield"]:
            assert r["geometry_drc"] and not r["open"]
            assert all(
                "unverified_return" in x["full_trunk"]["failures"]
                for x in r["link"]["pairs"][0]["corners"]
            )
        failures[name] = r.get("error", r.get("link", {}).get("metrics"))
    return failures


def transfer():
    # Extra fixed contacts and a separate grounded tap on a geometry coupon.
    # Retain all attempted separations before rotating the second valid variant.
    rows = []
    for delta in (0, -2500, -2400, -2700, -2100):
        for turns in range(4) if delta == -2400 else [0]:
            b = alternating(4000, True)
            b.update(
                through_um=[340, 300, 600],
                min_finished_um=250,
                dielectric=[75, 578, 75],
            )
            b["coupled"][0].update(free=8000, transitions=2, via_pitch_um=1000)
            next(p for p in b["parts"] if p["id"] == "X1")["at"][1] += delta
            for _ in range(turns):
                for p in b["parts"]:
                    x, y = p["at"]
                    p.update(at=[b["size"][1] - y, x], rot=(p.get("rot", 0) + 90) % 360)
                for pt, _dia in b["npth"]:
                    x, y = pt
                    pt[:] = [b["size"][1] - y, x]
                b["size"] = b["size"][::-1]
            q = dict(
                op="solve",
                solver="link",
                board=b,
                detail=True,
                link=dict(read(SRC)["link"], full_trunk=True),
            )
            r = run(q, strict=False)
            rows.append(
                dict(
                    tap_shift=delta,
                    rotation=90 * turns,
                    ok=r.get("ok", False),
                    error=r.get("error") or r.get("failure"),
                    expanded=r.get("expanded"),
                )
            )
            # All eight layouts are engineering targets. Preserve achieved
            # baselines, prohibit newly missing endpoints and count every miss.
            rows[-1]["target_met"] = rows[-1]["ok"]
            if not rows[-1]["ok"]:
                assert delta not in (-2500, -2400) or (
                    delta == -2400 and turns in (1, 3)
                )
                assert set(r["open"]) == {"DM", "DP"}
                assert all("budget" in r["errors"][net] for net in r["open"])
            if rows[-1]["ok"]:
                replay = run(
                    dict(op="check", board=b, routes=r["routes"], link=q["link"])
                )
                assert replay["ok"] and replay["geometry_drc"]
    return rows


def main():
    original = case("original")
    stock = case("stock", 80)
    launch = case("launch", 75)
    assert not original["ok"] and not stock["ok"] and launch["ok"]
    assert set(original["result"]["open"]) == set(
        original["board"]["coupled"][0]["nets"]
    )
    assert (
        not stock["result"]["open"]
        and stock["link_metrics"]["full_trunk"]["diff_range_ohm"][1]
        > stock["link"]["max_ohm"]
    )
    assert (
        launch["board"]["parts"]
        == stock["board"]["parts"]
        == original["board"]["parts"]
    )
    assert launch["nets"] == stock["nets"] == original["nets"]
    assert launch["result"]["routes"] == stock["result"]["routes"]
    for v in (stock, launch):
        a = deepcopy(v["board"])
        a["dielectric"] = original["board"]["dielectric"]
        for k in ("transitions", "via_pitch_um"):
            a["coupled"][0].pop(k)
        assert a == original["board"]
        assert v["result"]["geometry_drc"]
        assert v["result"]["coupled"][0]["paired_transitions"] == 2
        assert (
            max(v["result"]["coupled"][0]["stub_um"])
            <= v["board"]["coupled"][0]["max_stub_um"]
        )
        cold = run(
            dict(
                op="check",
                board=v["board"],
                routes=v["result"]["routes"],
                detail=True,
                link=v["link"],
            )
        )
        assert cold["ok"] == v["ok"] and cold["link"]["metrics"] == v["link_metrics"]
    cam = OUT / "launch" / "cam"
    checked = verify(cam, launch["board"], launch["result"]["routes"], entries())
    assert checked["status"] == "consistent"
    result = dict(
        engine=sha(EXE),
        source=sha(SRC),
        cam=checked,
        reference=back_reference(cam, launch),
        negative=faults(launch),
        numeric=mesh(launch),
        coupons=transfer(),
        measured=False,
        qualified=False,
    )
    for tag, v in [("original", original), ("stock", stock), ("launch", launch)]:
        result[tag] = dict(
            candidate=sha(OUT / tag / "candidate.json"),
            ok=v["ok"],
            trials=v["trials"],
            metrics=v["link_metrics"],
        )
    save(OUT / "results.json", result)
    print(checked, result["coupons"], result["numeric"]["max_relative_change"])


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("checks require assertions")
    main()
