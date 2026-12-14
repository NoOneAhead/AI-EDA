"""A/B board trials. No vendor upload, fixture execution or firmware."""

import math
import re
import shutil
import tempfile
from pathlib import Path

from common_020 import EXE, call, solve
from component21 import digest, dump, read, require, save
from freeze_021 import BASE, stamp
from supply_020 import operating
from verify_011 import verify

OUTPUT = Path("output/v0.21.0")
E = Path("examples/component21")
P = Path("output/v0.20.0/supplies/p06")


def query(op, m=None, **kw):
    return call("component", "-", data=dict(op=op, **({"mpn": m} if m else {}), **kw))


def parts(code):
    return dict(re.findall(r'(?m)^(\w+)\s*=\s*device\("([^"]+)"\)', code))


def models(code):
    pack = {}
    heights = {}
    ids = {}
    for ref, m in parts(code).items():
        d = query("inspect", m, detail=True)
        ids[ref] = [m, d["revision"]]
        dim = d["dimensions"]
        if not dim or d["category"] == "connector":
            continue
        if dim[2][2]:
            heights[ref] = dict(height=dim[2][2] + 100)
        if not all(a[2] for a in dim):
            continue
        kind = "chip" if len(d["pins"]) == 2 else "gullwing"
        pack[m] = dict(
            package=d["package"],
            family=kind,
            dimensions=dim,
            source="component:" + d["uid"],
            revision=d["revision"],
            page=d["sources"][0].get("page"),
        )
    return pack, heights, ids


def manufacture(f, options):
    return call(
        "manufacture",
        f,
        dict(op="manufacturing_check", profile="economy", detail=True, **options),
    )


def trace(f, a, b):
    r = solve(dict(op="path", **{"from": a, "to": b}, plating_um=20), f, False)
    return r.get("metrics", r)


def assess(f, req=None):
    folder = f.parent
    code = f.read_text()
    info = call("eval", f)
    require(
        info["erc"] == "pass" and info["constraints"]["hard"] == "pass", "board checks"
    )
    pack, h, ids = models(code)
    design = dict(
        unit="um", board=f.as_posix(), packages=pack, seating={"default": 100}
    )
    mechanical = call("assembly", "-", data=dict(op="check", design=design))
    save(folder / "assembly.json", design)
    options = dict(finish="ENIG") if folder.name in ("rails", "sensitive") else {}
    mfg = manufacture(f, options)
    record = dict(
        sha256=digest(f),
        engine=digest(EXE),
        inputs=ids,
        info=info,
        mechanical=mechanical,
        manufacture=mfg,
        mounting="100 um planar solder offset scenario. No tooling or fixture proof.",
    )
    if req:
        r = solve(req, f, False)
        save(folder / "request.json", req)
        record["electrothermal"] = r
    if "net SW " in code:
        record["paths"] = {
            a: trace(f, a, b)
            for a, b in [
                ("U1.SW", "L1.1"),
                ("U1.FB", "RT.2"),
                ("U1.CB", "CB.1"),
                ("U1.VIN", "C1.1"),
            ]
        }
    with tempfile.TemporaryDirectory() as tmp:
        cam = Path(tmp) / "release"
        views = Path(tmp) / "view"
        record["package"] = call(
            "manufacture",
            f,
            dict(op="manufacturing_package", profile="economy", **options),
            "--out",
            cam,
            strict=False,
        )
        if (cam / "manifest.json").is_file():
            record["verify"] = call("manufacturing_verify", cam)
            record["independent"] = verify(cam)
            target = folder / "cam"
            if target.exists():
                require(
                    {p.name: digest(p) for p in cam.iterdir()}
                    == {p.name: digest(p) for p in target.iterdir()},
                    "existing CAM differs",
                )
            else:
                shutil.copytree(cam, target)
        if not options:
            call("export", f, "--out", views, "--views")
            record["export"] = call("verify", views)
            for name in ("schematic.svg", "board.svg"):
                shutil.copyfile(views / name, folder / name)
        else:
            record["export"] = "process-aware manufacturing_package above"
    record["software"] = bool(
        record.get("independent", {}).get("cam_verified")
        and not mechanical["counts"]["fail"]
        and (not req or record["electrothermal"].get("numeric", {}).get("converged"))
    )
    record.update(hardware=False, approved=False)
    save(folder / "report.json", record)
    print(
        folder,
        info["parts"],
        info["nets"],
        mechanical["counts"],
        mfg["status"],
        mfg["dft"]["accessible"],
        record["software"],
        record.get("electrothermal", {}).get("error"),
        flush=True,
    )
    return record


def supply(n, base=None):
    q = read(base or E / (n + ".json"))
    z = solve(q)
    folder = OUTPUT / ("A" if base else "B") / n
    save(folder / "intent.json", q)
    f = folder / "source.board"
    f.write_bytes(z.pop("board").encode())
    if base:
        require(
            f.read_bytes() == (P / "source.board").read_bytes(), "historical replay"
        )
    save(folder / "synthesis.json", z)
    return assess(
        f,
        operating(
            z,
            field=False,
            detail=False,
            deposits=False,
            spread="area",
            copper_faces=True,
            observe="U1",
            side_um=2000,
            thermal_um=500,
            raster_um=50,
        ),
    )


def probes(original):
    s = (P / "source.board").read_text()
    head, tail = s.split("\n", 1)
    _, height, _ = models(s)
    z = read(OUTPUT / "A/p06/synthesis.json")
    rows = {}
    for name, extra in [("rails", []), ("sensitive", ["SW", "FB", "BOOT"])]:
        nets = ["GND", "VIN", "VOUT"] + extra
        opts = dict(
            assembly=height,
            test=dict(
                mode="bed",
                face="top",
                add=nets,
                no_stub=[] if extra else ["SW", "FB", "BOOT"],
            ),
        )
        f = OUTPUT / "A" / name / "source.board"
        f.parent.mkdir(exist_ok=True, parents=True)
        f.write_bytes((head + "\nmanufacture " + dump(opts) + "\n" + tail).encode())
        r = assess(
            f,
            operating(
                z,
                field=False,
                detail=False,
                deposits=False,
                spread="area",
                copper_faces=True,
                observe="U1",
                thermal_um=500,
                raster_um=50,
            ),
        )
        data = dict(
            coverage=r["manufacture"]["dft"],
            old_coverage=original["manufacture"]["dft"],
            paths=r["paths"],
            added={},
            decision="isolated review only",
        )
        if extra:
            for i, net in enumerate(extra, 4):
                m = trace(f, "U1." + ("CB" if net == "BOOT" else net), f"TPM{i}.1")
                # Treat the entire port path as an upper screening scenario; it contains shared copper.
                c = (
                    m["delay_s"] / m["min_ohm"]
                    + 8.8541878128e-12 * 4.2 * (0.0012**2) / 0.00018
                )
                for probe in [0, 1e-12, 10e-12]:
                    cap = c + probe
                    x = dict(added_f=cap, probe_f=probe)
                    if net == "SW":
                        x.update(
                            charging_w=cap * 24**2 * 500000, edge_a=cap * 24 / 8e-9
                        )
                    elif net == "FB":
                        rt = 1 / (1 / 100000 + 1 / 13700)
                        x.update(
                            pole_hz=1 / (2 * math.pi * rt * cap),
                            gain_500k=1
                            / math.hypot(1, 2 * math.pi * 500000 * rt * cap),
                            dc_loading_fraction=rt / (rt + 1e7) if probe else 0.0,
                        )
                    else:
                        x.update(relative_to_bootstrap=cap / 1e-7)
                    data["added"].setdefault(net, dict(path=m, scenarios=[]))[
                        "scenarios"
                    ].append(x)
            data.update(
                decision="blocked for functional release",
                scope="Full port path delay/Z plus 1.2 mm square parallel plate on 180 um FR4. 8 ns assumed SW edge. FB 10 Mohm probe. Only deenergized continuity by default. No loop or switching certification. BOOT requires differential probing referenced to SW.",
            )
        rows[name] = data
    save(OUTPUT / "A/probes.json", rows)


def fixture():
    f = OUTPUT / "B/fixture/source.board"
    f.parent.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(E / "fixture.board", f)
    q = dict(
        op="electrothermal",
        basis="Geometry and injected 20 mW/30 mW device scenarios only. No inferred bus activity, no junction.",
        ambient_c=30,
        temp_c=30,
        h_w_m2k=10,
        thermal_um=500,
        raster_um=50,
        plating_um=20,
        h_um=900,
        seed_um=1200,
        port_diameter_um=240,
        tree={
            "op": "tree",
            "vin_v": 3.3,
            "basis": "Assumed aggregate DC inlet currents, no traffic simulation.",
            "source": "J1.1",
            "return": "J1.2",
            "stages": [],
            "loads": [
                {
                    "id": "U1",
                    "rail": "input",
                    "amps": 0.02 / 3.3,
                    "pin": "U1.VDD",
                    "return": "U1.VSS",
                },
                {
                    "id": "U2",
                    "rail": "input",
                    "amps": 0.03 / 3.3,
                    "pin": "U2.VCC",
                    "return": "U2.GND",
                },
            ],
        },
        spread="area",
        observe="U1",
        copper_faces=True,
    )
    return assess(f, q)


def main():
    stamp("pre_board")
    a = supply("p06", P / "intent.json")
    probes(a)
    bs = [supply("ldo"), supply("buck"), fixture()]
    group = read(BASE / "intake.json")
    usage = {
        r["mpn"]: [
            i
            for i, v in zip(["ldo", "buck", "fixture"], bs)
            if r["mpn"] in {z[0] for z in v["inputs"].values()} and v["software"]
        ]
        for r in group
    }
    save(
        BASE / "outcome.json",
        dict(
            used=usage,
            success=sum(map(bool, usage.values())),
            total=len(group),
            engine=digest(EXE),
        ),
    )
    stamp("after")


if __name__ == "__main__":
    main()
