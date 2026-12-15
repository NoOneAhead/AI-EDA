"""Routed differential link tests, with fixed electrical terminals and no route hints."""

from pathlib import Path
import math
import os
from copy import deepcopy
from tempfile import TemporaryDirectory

from boards_022 import board, part
from boards_023 import contacts, interface
from library_022 import pkg, land
from common_024 import run, save, sha, EXE
from cam_022 import verify
from library_023 import entries

OUT = Path(os.getenv("LINK32_OUT", "build/s32/link/results.json"))


def fixture(
    shift=0,
    via=False,
    barrier=False,
    taps=False,
    pitch=300,
    width=150,
    gap=150,
    spread=None,
):
    d = board(36000, 22000, 4, ["GND"], False)
    d.update(process="ML23", budget=1000, line=width, gap=gap)
    nets = ["DP", "DM"]
    for idx, x in enumerate([3000, 33000]):
        bottom = bool(idx and via)
        contacts(
            d,
            "J" + str(idx + 1),
            x,
            10000 - 635 + idx * shift,
            ["GND", *nets],
            270 if bottom else 90,
            bottom,
        )
    c = dict(
        nets=nets,
        pins=[["J1.2", "J1.3"], ["J2.2", "J2.3"]],
        pitch=pitch,
        skew=50,
        free=6500,
        reference=2,
        stitch=2000,
    )
    if spread:
        c["via_pitch_um"] = spread
    if barrier:
        d["npth"].append([[18000, 10000], 4400])
    if taps:
        c["max_stub_um"] = 1200
        fp = pkg(
            "testpad",
            1000,
            2400,
            200,
            {"a": land(300, 300)},
            [
                ["1", "A", "passive", [0, -1050], "a"],
                ["2", "B", "passive", [0, 1050], "a"],
            ],
            {
                "scope": "Two additional fixed sensing pads. No ESD or connector behavior."
            },
        )
        part(d, "X1", "TEST_TAP", 23000, 10000, {"1": "DP", "2": "DM"}, fp)
    d["coupled"] = [c]
    return d


def limits():
    return dict(
        basis="Uncalibrated uniform dielectric engineering corners",
        corners=[
            dict(er=4.1, etch_um=0, dielectric_scale=1.0),
            dict(er=4.25, etch_um=-1, dielectric_scale=0.96),
            dict(er=3.95, etch_um=1, dielectric_scale=1.04),
        ],
        min_ohm=80,
        max_ohm=100,
        max_delay_ps=250,
        max_skew_ps=1,
    )


def solve(d, solver="link", **extra):
    return run(
        dict(op="solve", board=d, solver=solver, serial=True, detail=True, **extra),
        strict=False,
    )


def alternating(stub=8000, protector=False):
    # Geometry coupon only. Repeated row contacts, two trunk terminals
    # and optionally two lateral taps with an actual ground pad on the lane.
    d = fixture(width=152, gap=150, pitch=304)
    d["dielectric"] = [80, 568, 80]
    d["parts"] = []
    ps = [-750, -250, 250, 750]
    labels = ["DM", "DP", "DM", "DP"]
    fp = pkg(
        "edge",
        1800,
        1300,
        100,
        {"a": land(300, 1150, 50, 50)},
        [
            [str(i + 1), k, "passive", [x, 0], "a"]
            for i, (x, k) in enumerate(zip(ps, labels))
        ],
        {"scope": "Alternating row, geometry coupon only."},
    )
    part(
        d, "A1", "COMB", 18000, 4500, {str(i + 1): k for i, k in enumerate(labels)}, fp
    )
    fp = pkg(
        "edge",
        1000,
        1100,
        100,
        {"a": land(300, 850, 50, 50)},
        [["1", "DP", "passive", [-250, 0], "a"], ["2", "DM", "passive", [250, 0], "a"]],
        {"scope": "Two-pin receiver coupon"},
    )
    part(d, "A2", "MATE", 18000, 19000, {"1": "DP", "2": "DM"}, fp)
    contacts(d, "J1", 15000, 3500, ["GND"])
    contacts(d, "J2", 15000, 19000, ["GND"])
    if protector:
        fp = pkg(
            "esd",
            2150,
            2400,
            1000,
            {"a": land(400, 950, 60, 40)},
            [
                ["1", "DP", "passive", [-650, -1100], "a"],
                ["2", "DM", "passive", [650, -1100], "a"],
                ["3", "GND", "passive", [0, 1100], "a"],
            ],
            {"scope": "Geometry only, no clamp model"},
        )
        part(d, "X1", "TAPS", 18000, 10500, {"1": "DP", "2": "DM", "3": "GND"}, fp)
    d["coupled"][0].update(
        pins=[["A1.2", "A1.3"], ["A2.1", "A2.2"]], max_stub_um=stub, free=7000
    )
    return d


def check(d, routes, spec=None):
    q = dict(op="check", board=d, routes=routes, detail=True)
    if spec is not None:
        q["link"] = spec
    return run(q, strict=False)


def proof(d, r):
    result = r["link"]
    assert result["ok"] and result["qualified"] is False and result["protocol"] is False
    errors = []
    for pair in result["pairs"]:
        for corner in pair["corners"]:
            x = result["conditions"]["corners"][corner["index"]]
            barrel = sum(v["barrel_um"] for v in pair["transitions"])
            if barrel:
                assert x["dielectric_scale"] == 1
            arrival = [barrel * 1e6 * math.sqrt(x["er"]) / 299792458] * 2
            for sec in corner["sections"]:
                assert math.isclose(sec["diff_ohm"], 2 * sec["odd_ohm"], rel_tol=1e-12)
                coupled = sec["coupled_um"]
                for j in range(2):
                    arrival[j] += 1e6 * (
                        coupled * sec["odd_s_m"]
                        + (sec["length_um"][j] - coupled) * sec["single_s_m"]
                    )
                assert sec["field_residual_inf"] < 1e-6
                if corner["index"] == 0:
                    # Same numerical kernel on a finer grid. This is a mesh
                    # sensitivity check, not independent EM calibration.
                    finer = run(
                        dict(
                            op="section",
                            board=d,
                            net=pair["nets"][0],
                            layer=sec["layer"],
                            section=dict(er=x["er"], mesh_um=sec["mesh_um"] / 2),
                            basis="same stack, finer cross section",
                        )
                    )
                    errors.append(
                        abs(finer["metrics"]["diff_ohm"] / sec["diff_ohm"] - 1)
                    )
            assert all(
                math.isclose(u, v, abs_tol=1e-8)
                for u, v in zip(arrival, corner["delay_ps"], strict=True)
            )
    return dict(
        metrics=result["metrics"],
        max_mesh_delta=max(errors),
        routes_sha256=result["routes_sha256"],
    )


def variants():
    yield "flat", fixture()
    yield "offset", fixture(shift=110)
    yield "process_guard", fixture(width=152, gap=152, pitch=304)
    yield "barrier", fixture(barrier=True)
    rotate = fixture(shift=-300, barrier=True)
    for p in rotate["parts"]:
        p["at"] = [s - u for s, u in zip(rotate["size"], p["at"])]
        p["rot"] = (p["rot"] + 180) % 360
    for pos, _ in rotate["npth"]:
        pos[:] = [s - u for s, u in zip(rotate["size"], pos)]
    yield "rotated", rotate
    yield "extra_pads", fixture(taps=True)
    yield "alternating", alternating()
    yield "alternating_taps", alternating(protector=True)
    # The original 130/100 development case is kept separate from 150/150.
    yield "legacy_fine", fixture(width=130, gap=100, pitch=250)


def ledger(r, limit):
    assert r["expanded"] <= limit
    assert r["expanded"] == sum(v["expanded"] for v in r["diagnostic"]["net"].values())


def artwork(d, spec=None):
    query = dict(op="solve", board=d, solver="link", serial=True, detail=True)
    if spec is not None:
        query["link"] = spec
    with TemporaryDirectory(dir=OUT.parent) as tmp:
        dest = Path(tmp) / "out"
        r = run(query, dest)
        assert r["ok"], str(r)[:380]
        assert check(d, r["routes"], spec)["ok"]
        v = verify(dest, d, r["routes"], entries())
        assert v["status"] == "consistent"
        return r, v


def reject(d):
    cases = {}
    controls = [
        ("corner", dict(limits(), max_ohm=91)),
        ("delay", dict(limits(), max_delay_ps=100)),
        ("opposite_face", limits()),
    ]
    for name, q in controls:
        chosen = d if name != "opposite_face" else fixture(via=True, spread=900)
        result = solve(chosen, link=q)
        assert not result["ok"] and not result["link"]["ok"]
        rows = result["link"]["pairs"][0]["corners"]
        assert any(not c["ok"] for c in rows)
        if name == "corner":
            assert rows[0]["ok"] and not rows[2]["ok"]
        cases[name] = result["link"]["metrics"]
        with TemporaryDirectory(dir=OUT.parent) as tmp:
            path = Path(tmp) / "forbidden"
            denied = run(
                dict(op="solve", board=chosen, solver="link", link=q),
                path,
                strict=False,
            )
            assert not denied.get("ok", False) and not path.exists()
    r = solve(d)
    for q in [
        dict(limits(), basis=""),
        dict(limits(), corners=[]),
        dict(limits(), undocumented=True),
    ]:
        assert not check(d, r["routes"], q).get("ok", False)
    for bound in [0, 1, 5, 10]:
        r = solve(fixture(barrier=True), board_limit=bound)
        ledger(r, bound)
        assert not r["ok"]
    cases["budget_caps"] = [0, 1, 5, 10]
    for k, b in [
        ("interleaved_4mm", alternating(4000, True)),
        ("narrow_via", fixture(via=True)),
        ("tight_tap", fixture(taps=True)),
    ]:
        if k == "tight_tap":
            b["coupled"][0]["max_stub_um"] = 100
        result = solve(b)
        assert not result["ok"]
        cases[k] = dict(failure=result["failure"], charged=result["expanded"])
    return cases


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    results = {}
    for name, d in variants():
        r, cam = artwork(d, limits())
        ledger(r, 100000)
        row = dict(
            verified=cam, geometry=r["coupled"], expanded=r["expanded"], **proof(d, r)
        )
        if "max_stub_um" not in d["coupled"][0]:
            old = solve(d, "guided")
            row["guided"] = dict(
                ok=old["ok"],
                failure=old.get("failure"),
                reported_expanded=old["expanded"],
            )
            if name == "barrier":
                assert not old["ok"]
        if name == "alternating_taps":
            assert cam["pads_and_probes"] == 11
            changed = deepcopy(r["routes"])
            next(v for v in changed if v["net"] == "DP")["lines"].pop()
            assert not check(d, changed, limits()).get("ok", False)
        results[name] = row
    for key, d in [
        ("transition", fixture(via=True, spread=900)),
        ("can_rs", interface()),
    ]:
        r, cam = artwork(d)
        results[key] = dict(verified=cam, geometry=r["coupled"], expanded=r["expanded"])
        if key == "transition":
            assert r["coupled"][0]["paired_transitions"] == 1
            modified = deepcopy(r["routes"])
            next(v for v in modified if v["net"] == "GND")["vias"].pop()
            assert not check(d, modified).get("ok", False)
    failures = reject(fixture())
    save(OUT, dict(executable_sha256=sha(EXE), results=results, negative=failures))
    print(len(results), "CAM and replay cases")
    print(
        "largest relative mesh change",
        max(v.get("max_mesh_delta", 0) for v in results.values()),
    )
    print(failures)


if __name__ == "__main__":
    main()
