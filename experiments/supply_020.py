"""Build and compare real supply candidates, preserving unsuccessful runs."""

import shutil
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from cluster_020 import BASE
from common_020 import EXE, LIB, OUT, call, digest, read, save, solve
from verify_011 import verify


def compact(files, target, names):
    for f in files.iterdir():
        if f.name in names or f.suffix in [".drl", ".gbr"]:
            shutil.copyfile(f, target / f.name)


def physical(f, folder, archive=False):
    a = call("eval", f, strict=False)
    if "nets" not in a:
        return dict(info=a, valid=False)
    stack = call("stack", f)
    model = call(
        "assembly",
        "-",
        data=dict(op="check", design=dict(unit="um", board=f.as_posix())),
        strict=False,
    )
    mfg = call(
        "manufacture",
        f,
        dict(op="manufacturing_check", profile="economy"),
        strict=False,
    )
    paths = {}
    if a["nets"] > 3:
        for u, v in [
            ("U1.SW", "L1.1"),
            ("RT.2", "U1.FB"),
            ("C1.1", "U1.VIN"),
            ("CB.1", "U1.CB"),
        ]:
            r = solve({"op": "path", "from": u, "to": v, "plating_um": 20}, f, False)
            paths[u] = r.get("metrics", r)
        ic = call("inspect", f, "U1")
        cap = call("inspect", f, "C1")
        net = lambda part, k: next(
            z["at_um"]
            for z in part["pins"]
            if z["net"] == k and not (part == ic and z["id"] == "U1.5")
        )
        xy = [net(ic, "VIN"), net(cap, "VIN"), net(cap, "GND"), net(ic, "GND")]
        paths["loop"] = dict(
            vertices_um=xy,
            projected_mm2=abs(
                sum(x * Y - X * y for ((x, y), (X, Y)) in zip(xy, xy[1:] + xy[:1]))
            )
            * 5e-7,
            scope="contact polygon, no return shape or vertical term",
        )
    result = dict(
        info=a, stack=stack, mechanical=model, manufacture=mfg, paths=paths, valid=False
    )
    with TemporaryDirectory() as d:
        cam = Path(d) / "release"
        package = call(
            "manufacture",
            f,
            dict(op="manufacturing_package", profile="economy"),
            "--out",
            cam,
            strict=False,
        )
        result["package"] = package
        if (cam / "manifest.json").exists():
            result["verify"] = call("manufacturing_verify", cam)
            result["independent"] = verify(cam)
            result["valid"] = (
                a.get("erc") == "pass"
                and model.get("counts", {}).get("fail") == 0
                and mfg["status"] in ["pass", "review_required"]
                and result["independent"]["cam_verified"]
            )
            if archive:
                target = folder / "cam"
                if target.exists():
                    assert {i.name: i.read_bytes() for i in target.iterdir()} == {
                        i.name: i.read_bytes() for i in cam.iterdir()
                    }
                else:
                    shutil.copytree(cam, target)
        if archive:
            path = Path(d) / "views"
            call("export", f, "--out", path, "--views")
            result["export"] = call("verify", path)
            for name in ["board.svg", "schematic.svg"]:
                shutil.copyfile(path / name, folder / name)
    return result


def operating(supply, **kw):
    q = dict(
        BASE,
        thermal_um=1000,
        raster_um=100,
        h_um=900,
        seed_um=1200,
        port_diameter_um=240,
        tree=supply["tree"],
        basis=supply["tree"]["basis"],
        field=True,
    )
    q.update(kw)
    return q


def review(name, req, thermal, archive=False):
    start = time.perf_counter()
    folder = OUT / "supplies" / name
    folder.mkdir(parents=True, exist_ok=True)
    s = solve(req, strict=False)
    f = folder / "source.board"
    if "board" not in s:
        save(folder / "intent.json", req)
        return dict(
            name=name,
            status="rejected",
            valid=False,
            reason=s,
            time_s=time.perf_counter() - start,
        )
    f.write_bytes(s.pop("board").encode())
    assert digest(f) == s["design"]
    save(folder / "intent.json", req)
    save(folder / "synthesis.json", s)
    p = physical(f, folder, archive)
    save(folder / "review.json", p)
    row = dict(
        name=name,
        status="rejected",
        valid=p["valid"],
        rules=[
            req["width_um"],
            req["copper_um"],
            req.get("variant"),
            req.get("cin_count"),
            req.get("cout_count"),
            req.get("stitch_mm"),
        ],
        design=s["design"],
        time_s=time.perf_counter() - start,
    )
    if "nets" not in p["info"]:
        row["reason"] = p["info"]
        return row
    q = operating(s, **thermal)
    save(folder / "request.json", q)
    v = solve(q, f, False)
    save(folder / "electrothermal.json", v)
    if "metrics" not in v:
        row["reason"] = v
        return row
    m = v["metrics"]
    budget = v["tree"]
    eff = m["external_w"] / budget["metrics"]["input_w"]
    status = p["manufacture"]["status"]
    ripple = s["metrics"].get("ripple_pp_v")
    valid = (
        p["valid"]
        and v["status"] == "computed"
        and (
            not p["paths"]
            or all(
                p["paths"][k].get("length_um") is not None
                for k in ["U1.SW", "C1.1", "RT.2", "CB.1"]
            )
        )
    )
    row.update(
        valid=valid,
        status="review" if valid else "blocked",
        metrics=m,
        efficiency=eff,
        via=p["info"]["vias"],
        length=p["info"]["length_um"],
        sw_um=p["paths"].get("U1.SW", {}).get("length_um"),
        feedback_um=p["paths"].get("RT.2", {}).get("length_um"),
        projected_loop_mm2=p["paths"].get("loop", {}).get("projected_mm2"),
        ripple_v=ripple,
        mfg=status,
        conversion_micro_usd=p["manufacture"].get("cost_conversion_micro_usd"),
        time_s=time.perf_counter() - start,
    )
    if ripple is not None:
        row["meets_nominal"] = (
            m["rise_k"] <= req["max_rise_k"]
            and ripple < req["ripple_v"]
            and eff >= req["min_efficiency"]
        )
    return row


def main():
    linear = review("linear", read(LIB / "linear.json"), {}, True)
    print("linear", linear, flush=True)
    req = read(LIB / "industrial.json")
    jobs = [
        {},
        dict(variant=1),
        dict(variant=2),
        dict(width_um=500),
        dict(width_um=300),
        dict(copper_um=70),
        dict(copper_um=70, width_um=500),
        dict(cin_count=3),
        dict(cout_count=3),
        dict(stitch_mm=7),
        dict(stitch_mm=4),
        dict(stitch_mm=3, copper_um=70),
        dict(cout_count=1),
        dict(vin_max_v=40),
    ]
    rows = []
    for n, edit in enumerate(jobs):
        name = f"p{n:02}"
        a = review(name, dict(req, **edit), {}, n == 0)
        print(
            name,
            a["status"],
            a.get("metrics", {}).get("rise_k"),
            str(a.get("reason", ""))[:120],
            flush=True,
        )
        rows.append(a)
    valid = [r for r in rows if r.get("valid")]

    def axes(x):
        return [
            x["metrics"]["rise_k"],
            x["metrics"]["max_drop_v"],
            x["sw_um"],
            x["feedback_um"],
            x["via"],
            x["ripple_v"],
            -x["efficiency"],
        ]

    front = [
        x
        for x in valid
        if not any(
            axes(y) != axes(x) and all(a <= b for a, b in zip(axes(y), axes(x)))
            for y in valid
        )
    ]
    if not front:
        raise ValueError("all rejected")
    chosen = min(front, key=lambda x: (not x["meets_nominal"], *axes(x)))
    for name in [chosen["name"]]:
        folder = OUT / "supplies" / name
        if not (folder / "cam").is_dir():
            save(
                folder / "review.json", physical(folder / "source.board", folder, True)
            )
    choice = read(OUT / "supplies" / chosen["name"] / "intent.json")
    cool = []
    for k, sink in enumerate([25, 12]):
        model = dict(
            pin="U1.GND",
            basis="specified scenario at ground land, isolated TIM, no validated mechanical model",
            contact_k_w=2,
            sink_k_w=sink,
            tim_um=300,
            tim_k=2,
            area_mm2=9,
        )
        a = review("sink" + str(k), choice, dict(sinks=[model]))
        a["structure"] = "hypothetical interface, mechanical fit and cost unknown"
        cool.append(a)
    footprints = []
    for i, (w, h) in enumerate(
        [(44, 32), (42, 32), (46, 30), (42, 30), (40, 28), (38, 26)]
    ):
        g = review(f"area{i}", dict(choice, width_mm=w, height_mm=h), {})
        g.update(width_mm=w, height_mm=h)
        footprints.append(g)
        print("outline", w, h, g["status"], flush=True)
    result = dict(
        engine=digest(EXE),
        linear=linear,
        footprints=footprints,
        candidates=rows,
        pareto=[r["name"] for r in front],
        chosen=chosen["name"],
        criterion="nominal targets then rise, drop, SW length, FB length, via count, ripple, efficiency; screening only",
        sinks=cool,
        release=False,
        protection="reverse/surge/isolation unresolved",
    )
    save(OUT / "supplies/search.json", result)
    print("chosen", chosen, flush=True)


if __name__ == "__main__":
    main()
