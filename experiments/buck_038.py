"""Buck geometry, revision, ablation, terminal and fabrication replay.

Uses the same external Python tools as cam_024 only for independent readback.
Requires an unused output directory. No placement or trace geometry as input.
"""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import csv
import re
from math import dist

from cam_024 import audit
from common_024 import EXE, enc, read, run, save, sha


def flashes(path):
    table = {}
    commands = []
    current = None
    text = path.read_text()
    assert "%FSLAX46Y46*%" in text and "%MOMM*%" in text
    for row in text.splitlines():
        if m := re.fullmatch(r"%ADD(\d+)([RC]),([\d.X]+)\*%", row):
            code, kind, size = m.groups()
            dimensions = tuple(round(float(n) * 1000) for n in size.split("X"))
            assert len(dimensions) == (1 if kind == "C" else 2)
            table[code] = (kind == "C", dimensions[0], dimensions[-1])
        elif m := re.fullmatch(r"D(\d+)\*", row):
            current = table[m[1]]
        elif row.startswith("X"):
            m = re.fullmatch(r"X(\d+)Y(\d+)D03\*", row)
            assert m and current and int(m[1]) % 1000 == 0 and int(m[2]) % 1000 == 0
            commands.append((int(m[1]) // 1000, int(m[2]) // 1000, *current))
        else:
            assert row.startswith(
                ("G04 ", "%TF.", "%FS", "%MO", "%LPD", "G01*", "M02*")
            ), row
    return Counter(commands)


def verify_cam(path, v):
    report = audit(path)
    assert report["source"] == v["revision"]
    assert read(path / "manifest.json")["review_only"]
    ir = v["geometry"]["ir"]
    assert read(path / "physical.json") == ir
    assert (
        ir["layers"] == 4
        and ir["copper_um"] == [35] * 4
        and ir["dielectric_um"] == [180, 1100, 180]
    )
    w, h = ir["size_um"]
    outline = (path / "Outline.gbr").read_text()
    segments = [
        (int(x), int(y), d)
        for x, y, d in re.findall(r"X(\d+)Y(\d+)D0([12])\*", outline)
    ]
    pts = [(0, 0), (w, 0), (w, h), (0, h), (0, 0)]
    assert segments == [
        (1000 * x, 1000 * y, d)
        for p, q in zip(pts, pts[1:])
        for (x, y), d in ((p, "2"), (q, "1"))
    ]
    report["flashes"] = {}
    for z in (1, 4):
        for kind in ("Mask", "Paste"):
            paste = kind == "Paste"
            expected = Counter()
            for _, _, (x, y), layer, (a, b), circle, drill in ir["pads"]:
                if (drill and paste) or (not drill and z != layer):
                    continue
                delta = 0 if paste else 100
                expected[(x, y, circle, a + delta, b + delta)] += 1
            source = path / f"{kind}{z}.gbr"
            assert flashes(source) == expected
            report["flashes"][source.name] = sum(expected.values())
    report["scope"] = (
        "independent region, drill, outline, mask and stencil readback; nominal data only"
    )
    with (path / "placement.csv").open(newline="") as stream:
        placed = {r["Ref"]: r for r in csv.DictReader(stream)}
    with (path / "BOM.csv").open(newline="") as stream:
        bom = {r["Ref"]: r for r in csv.DictReader(stream)}
    assert len(placed) == len(bom) == len(ir["parts"])
    for name, package, _, (x, y), angle, _ in ir["parts"]:
        row = placed[name]
        assert row["Side"] == "Top" and int(row["Angle_ccw"]) == angle
        assert (round(float(row["X_mm"]) * 1000), round(float(row["Y_mm"]) * 1000)) == (
            x,
            y,
        )
        assert bom[name]["Footprint"] == package
        assert bom[name]["LibraryID"] in v["design"]["parts"]
    return report


def summarize(r, expected):
    assert (
        r["ok"]
        and r["geometry_ok"]
        and not any(r[k] for k in ("qualified", "measured", "release"))
    )
    d = r["design"]
    ir = r["geometry"]["ir"]
    assert len(d["branches"]) == len(expected["outputs"])
    assert len(ir["parts"]) == 1 + 11 * len(d["branches"])
    assert ir["size_um"] == [round(x * 1000) for x in expected["size_mm"]]
    assert all(x[-1] >= 200 for x in ir["tracks"])
    attempts = r["search"]["attempts"]
    assert len(attempts) == expected["variants"]
    best = min((x["rank"], x["index"]) for x in attempts if x["ok"])
    assert best == (r["rank"], r["selected"])
    assert (
        attempts[r["selected"]]["revision"]
        == r["revision"]
        == r["geometry"]["request"]["revision"]
    )
    assert r["failed"] == sum(not t["ok"] for t in attempts)
    pads = {id: p for id, n, p, *_ in ir["pads"]}
    actual = {id: n for id, n, *_ in ir["pads"]}
    assert len(actual) == len(ir["pads"])
    expected_net = {}

    def check(ref, nets):
        for pin, net in enumerate(nets, 1):
            expected_net[f"{ref}.{pin}"] = net

    def header(ref, positive):
        check(ref, [positive, "GND", positive, "GND"])

    header("J0", "VIN")
    spacings = []
    for item, requested in zip(d["branches"], expected["outputs"]):
        k = item["id"]
        assert all(item[n] == v for n, v in requested.items())
        sw, fb, boot, out = [s + k for s in ("SW", "FB", "BOOT", "OUT")]
        check("U" + k, ["GND", sw, "VIN", fb, "VIN", boot])
        check("B" + k, [boot, sw])
        check("T" + k, [out, fb])
        check("R" + k, [fb, "GND"])
        check("L" + k, [sw, out])
        for n in ("C", "I0", "I1"):
            check(n + k, ["VIN", "GND"])
        for n in ("O0", "O1"):
            check(n + k, [out, "GND"])
        header("J" + k, out)
        for first, last in [("U" + k + ".3", "I"), ("L" + k + ".2", "O")]:
            spacings.append(
                max(dist(pads[first], pads[last + str(n) + k + ".1"]) for n in (0, 1))
            )
    assert expected_net == actual
    return dict(
        revision=r["revision"],
        valid=len(attempts) - r["failed"],
        distinct=r["distinct_copper"],
        selected=r["selected"],
        criteria=dict(zip(r["search"]["rank_order"], r["rank"])),
        max_input_mm=max(spacings[::2]) * 0.001,
        max_output_mm=max(spacings[1::2]) * 0.001,
        elapsed_us=r["total_us"],
        metrics=r["metrics"],
        screening_ok=r["screening_ok"],
        attempts=attempts,
    )


def verify(source, folder, power):
    q = read(source)
    folder.mkdir(exist_ok=False, parents=True)
    assert q["detail"] and q["op"] == "buck_layout"
    report = dict(
        request_sha256=sha(source),
        binary_sha256=sha(EXE),
        qualified=False,
        measured=False,
        release=False,
        layouts={},
        rejected={},
    )
    for name, patch in [
        ("local", {}),
        ("base", dict(return_policy="base")),
        ("single5", dict(stage="layout", outputs=q["outputs"][:1])),
        ("single33", dict(stage="layout", outputs=q["outputs"][1:])),
        ("swap", dict(stage="layout", outputs=q["outputs"][::-1])),
        ("resize", dict(stage="layout", size_mm=[65, 46])),
    ]:
        job = {**q, **patch}
        path = folder / name
        path.mkdir()
        save(path / "request.json", job)
        r = run(job, path / "CAM", strict=False)
        save(path / "result.json", r)
        print(name, r.get("status"), r.get("error"), r.get("selected"), flush=True)
        info = summarize(r, job)
        info["readback"] = verify_cam(path / "CAM", r)
        if job.get("stage") != "layout":
            assert r["audit"]["copper"]["revision"] == r["revision"]
            assert not r["audit"]["release"]
            info["audit"] = r["audit"]["summary"]
        else:
            assert r["status"] == "not_run" and r["screening_ok"] is None
        report["layouts"][name] = info
        (path / "design.board").write_text(
            r["geometry"]["request"]["text"], encoding="utf-8", newline="\n"
        )
    local = read(folder / "local/result.json")
    assert local["geometry"]["request"]["reinforce"]["patches"]
    compact = run(dict(q, stage="layout", detail=False))
    assert compact["revision"] == local["revision"] and len(enc(compact)) <= 2048
    report["compact_bytes"] = len(enc(compact))
    for k, change in [
        ("budget0", dict(variants=0)),
        ("budget17", dict(variants=17)),
        ("invalidV", dict(vin_v=[11, 42])),
        ("overload", dict(outputs=[dict(voltage_v=5, rated_a=2.2)])),
        ("unknown", dict(outputs=[dict(voltage_v=4, rated_a=1)])),
        ("tiny", dict(size_mm=[20, 20])),
        ("reversed", dict(load_fraction=[1, 0.1])),
        ("coordinates", dict(place={"J0": [100, 200]})),
        ("policy", dict(return_policy="unverified")),
    ]:
        fail = run({**q, **change}, strict=False)
        assert "error" in fail and not fail.get("ok"), k
        report["rejected"][k] = fail["error"]
    stale = dict(local["geometry"]["request"], revision="0" * 64)
    fail = run(stale, strict=False, exe=power)
    assert "E_CONFLICT" in fail["error"]
    report["rejected"]["stale_copper"] = fail["error"]
    save(folder / "summary.json", report)
    print("readback", len(report["layouts"]), "rejected", len(report["rejected"]))


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--input", type=Path, default=Path("examples/acceptance/buck38.json"))
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--power", type=Path, default=EXE)
    args = parser.parse_args()
    verify(args.input, args.out, args.power)
