"""Archived boards, actual CAM replay, external mesh readers and mechanical/electrical deltas."""

from pathlib import Path
import json
import subprocess
import struct
import numpy as np
import trimesh
from assembly_014 import OUT, EXE, api, design, save, sha, read, check, temp
from bench_040 import Probe


def verify_exchange(path):
    manifest = read(path / "manifest.json")
    assert all(sha(path / k) == v for k, v in manifest["sha256"].items())
    assert sha(path / "report.json") == (path / "review.sha256").read_text().strip()
    objects = {n["id"]: n for n in read(path / "assembly.json")["objects"]}
    scene = trimesh.load(path / "assembly.glb", force="scene", process=False)
    assert set(scene.graph.nodes_geometry) == set(objects)
    assert all(
        g.is_watertight and g.is_winding_consistent and g.volume > 0
        for g in scene.geometry.values()
    )
    back = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]])
    error = dict(bounds=0.0, frame=0.0, origin=0.0)
    expanded = []
    for k, n in objects.items():
        t, mesh = scene.graph[k]
        origin = 1e6 * back @ t[:3, 3]
        error["origin"] = max(error["origin"], np.abs(origin - n["frame"]["at"]).max())
        error["frame"] = max(
            error["frame"],
            np.abs(back @ t[:3, :3] - np.array(n["frame"]["axes"]).T).max(),
        )
        g = scene.geometry[mesh]
        pts = (trimesh.transform_points(g.vertices, t) @ back.T) * 1e6
        err = np.abs(np.array([pts.min(0), pts.max(0)]) - n["bounds"]).max()
        error["bounds"] = max(error["bounds"], err)
        expanded.append(pts[g.faces])
    # Binary STL independently decoded in mm, with no implied object identities.
    b = (path / "assembly.stl").read_bytes()
    count = struct.unpack_from("<I", b, 80)[0]
    assert len(b) == 84 + count * 50 and count == manifest["triangles"]
    records = np.ndarray(
        (count, 4, 3), "<f4", buffer=b, offset=84, strides=(50, 12, 4)
    ).astype(np.float64)
    tri = records[:, 1:, :] * 1000
    error["stl_glb"] = np.abs(tri - np.concatenate(expanded)).max()
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    assert (np.sum(normal * records[:, 0], axis=1) > 0).all()
    assert max(error.values()) < 0.01, error
    return dict(
        objects=len(objects),
        meshes=len(scene.geometry),
        triangles=count,
        error=error,
        reader="trimesh " + trimesh.__version__,
        closed_individual_meshes=True,
    )


def electrical(name, cam, ir):
    # Source of truth for pin positions is the CAM flash table, not the 3D transformation.
    r = json.loads(subprocess.check_output([EXE, "manufacturing_verify", cam]))
    assert r["status"] == "exact_replay"
    src = read(cam / "ir.json")
    pads = {
        row[0]: row
        for k, rows in src["base"].items()
        if k.endswith("_Cu.gbr")
        for row in rows
        if row[2] == "pad"
    }
    parts = {x["id"]: x for x in src["parts"]}
    objects = {x["id"]: x for x in ir["objects"]}
    assert len(pads) == ir["board"]["summary"]["pads"]
    for k, row in pads.items():
        pad = objects["pad/" + k]
        assert pad["frame"]["at"][:2] == row[4:6] and pad["meta"]["net"] == row[1]
        owner = parts[pad["meta"]["ref"]]
        if owner["dnp"] or owner["package"] == "TP":
            assert "pin/" + k not in objects
        else:
            pin = objects["pin/" + k]
            assert pin["frame"]["at"][:2] == row[4:6] and pin["meta"]["net"] == row[1]
    for x in ir["board"]["coverage"]:
        part = parts[x["ref"]]
        f = x["frame"]
        z = np.radians(part["rotation"])
        sign = 1 if part["face"] == 1 else -1
        assert np.allclose(
            f["axes"],
            [
                [sign * np.cos(z), sign * np.sin(z), 0],
                [-np.sin(z), np.cos(z), 0],
                [0, 0, sign],
            ],
        )
        assert f["handedness"] == 1 and f["at"][:2] == part["at"] and not part["dnp"]
        pin1 = pads.get(x["ref"] + ".1")
        if pin1:
            assert x["pin1_um"][:2] == pin1[4:6], x
    if name == "sense":
        for x, y, inside in [
            (24000, 26000, False),
            (41500, 30000, False),
            (25200, 4000, False),
            (16300, 4000, False),
            (4000, 4000, False),
            (30500, 12000, True),
        ]:
            v = api("contains", design=design(name), id="pcb", point=[x, y, -700])
            assert v["inside_or_on"] == inside, (x, y, v)
        assert set(p["face"] for p in ir["board"]["targets"]) == {1, 4}
    return dict(
        cam=r["status"],
        pads=len(pads),
        bottom=[p["id"] for p in parts.values() if p["face"] != 1 and not p["dnp"]],
    )


def incremental():
    d = design("adc")
    d["objects"] = {
        "gauge": dict(at=[0, 0, 10000], shape=dict(kind="box", size=[500, 500, 800]))
    }
    p = Probe(EXE)

    def query(**q):
        return p.call("inspect", topic="assembly", query=q)[0]

    start = query(op="open", design=d, view="full")
    after = [*api("object", design=d, id="part/U1")["frame"]["at"][:2], 700]
    r = query(
        op="update",
        revision=start["revision"],
        changes={"gauge": dict(at=after)},
        view="full",
        commit=True,
    )
    assert (
        not r["status"] == "pass"
        and query(op="summary")["revision"] == start["revision"]
    )
    d["objects"]["gauge"]["at"] = after
    cold = check(d)
    assert (
        cold["revision"] == r["revision"]
        and cold["issues"] == r["issues"]
        and cold["motions"] == r["motions"]
    )
    assert len(cold["issues"]) > len(start["issues"])
    assert r["stats"]["reused_nodes"] == start["instances"] - 1
    p.close()
    return dict(
        base=start["revision"],
        cold_match=True,
        rollback=True,
        reused=r["stats"]["reused_nodes"],
        tested_pairs=r["stats"]["pairs"],
        cold_pairs=cold["stats"]["pairs"],
    )


def main():
    cases = {}
    with temp() as tmp:
        root = Path(tmp)
        for name in ["edge", "sense", "sense-dnp", "adc", "mcu"]:
            d = design(name)
            path = root / name
            annotations = (
                dict(measure=design("export")["measure"]) if name == "edge" else {}
            )
            api("export", design=d, out=str(path), **annotations)
            ir = read(path / "assembly.json")
            r = read(path / "report.json")
            b = ir["board"]
            assert (
                r["status"] == "unknown"
                and not r["counts"]["fail"]
                and r["counts"]["unknown"] == r["pcb"]["missing_or_partial"]
            )
            assert all(t["status"] == "pass" for t in r["motions"].values())
            if name == "edge":
                assert np.allclose(
                    [v["distance_um"] for v in r["measures"]],
                    [850, 2060, 400],
                    atol=1e-5,
                    rtol=0,
                )
                assert (
                    r["pcb"]["size_um"] == [46000, 36000, 1600]
                    and r["pcb"]["mechanical_holes"] == 4
                    and len(b["coverage"]) == 16
                )
                assert len({p["net"] for p in b["targets"]}) == 7 and len(b["fit"]) == 4
                assert len([k for k in r["motions"] if k.startswith("probe/")]) == 7
                assert {x["a"] for x in r["issues"]} == {"part/J1", "part/J2"}
                assert all(abs(x["radial_um"] - 300) < 1e-9 for x in b["fit"])
            print(name, r["pcb"], flush=True)
            meta = electrical(name, Path(d["board"]), ir)
            cases[name] = dict(
                revision=r["revision"],
                status=r["status"],
                counts=r["counts"],
                summary=b["summary"],
                coverage=b["coverage"],
                case=b.get("case"),
                probes=b["targets"],
                fit=b.get("fit"),
                exchange=verify_exchange(path),
                electrical=meta,
            )
            if name in ["edge", "sense", "adc", "mcu"]:
                dest = OUT / name
                if not dest.exists():
                    api("export", design=d, out=str(dest), **annotations)
                assert (
                    read(dest / "manifest.json") == read(path / "manifest.json")
                    and verify_exchange(dest) == cases[name]["exchange"]
                )
        cases["adc"]["incremental"] = incremental()
        cases["mcu"]["original"] = api(
            "check", design=design("mcu-original"), error="overlapping holes"
        )
        diff = api("diff", base=design("edge25"), candidate=design("edge"))
        assert (
            not diff["changes"]["total"]
            and diff["reused"] == cases["edge"]["exchange"]["objects"]
            and diff["rechecked_pairs"] == 0
        )

        def side(n):
            return dict(
                job=f"output/v0.12.0/jobs/edge-{n}", cam=f"output/v0.12.0/cam/edge-{n}"
            )

        g = api(
            "geometry_diff",
            cmd="review",
            base=side(25),
            candidate=side(100),
            layer="B_Cu.gbr",
            step_um=1,
        )
        layer = g["files"]["B_Cu.gbr"]
        assert not layer["same_geometry_set"]
        cases["copper_only"] = dict(rigid=diff, copper=layer["area"])
        eco = design("pcb-eco")
        dest = root / "candidate"
        eco["out"] = str(dest)
        order = api(**eco, view="full")
        t = order["trials"][0]
        print("ECO", t["status"], t.get("error"), flush=True)
        assert not order["accepted"] and t["status"] == "unknown" and t["cold_match"], t
        proof = read(dest / t["path"] / "decision.json")
        assert proof["accepted"] and proof["replay"]["status"] == "exact_replay"
        assert check(t["design"])["revision"] == t["revision"]
        cases["pcb_eco"] = dict(
            accepted=order["accepted"],
            electrical=proof["status"],
            cam=proof["replay"]["status"],
            mechanical=t["status"],
            cold_match=t["cold_match"],
            scope=proof["assurance"],
            metrics=t["metrics"],
        )
        search = design("poses")
        original = check(search["base"])
        assert any(i["cause"] == "blocked_path" for i in original["issues"])
        search["out"] = str(root / "poses")
        decisions = api(**search, view="full")
        poses = []
        for request, candidate in zip(
            decisions["orders"], decisions["trials"], strict=True
        ):
            proof = read(root / "poses" / candidate["path"] / "decision.json")
            row = dict(
                pose=request["edits"][0]["set"],
                electrical=proof["status"],
                status=candidate["status"],
                failure=proof["solver"]["reason"],
                metrics=proof["solver"].get("metrics"),
                cold_match=candidate.get("cold_match"),
            )
            if proof["accepted"]:
                assert (
                    proof["replay"]["status"] == "exact_replay"
                    and candidate["cold_match"]
                )
                m = candidate["mechanical"]
                assert check(candidate["design"])["revision"] == candidate["revision"]
                row.update(
                    issues=m["counts"],
                    resolved=[x["cause"] for x in candidate["delta"]["resolved"]],
                )
            poses.append(row)
        suggest = decisions["review_first"]
        assert not decisions["accepted"] and suggest is not None and len(poses) == 5
        assert (
            poses[suggest]["issues"]["issues"] == 2
            and "blocked_path" in poses[suggest]["resolved"]
        )
        assert any(x["status"] == "rejected" for x in poses)
        cases["poses"] = dict(
            initial=original["counts"],
            review_first=suggest,
            selected=decisions["selected"],
            trials=poses,
        )
        print("poses", [(p["pose"], p["status"]) for p in poses], flush=True)
        save(OUT / "boards.json", cases)


if __name__ == "__main__":
    main()
