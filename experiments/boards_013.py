"""Real CAM, alternate BOM, replicated channels and independent numerical comparisons."""

import itertools
import shutil
import shapely as geo
from review_013 import (
    OUT,
    load,
    save,
    sha,
    review,
    side,
    job,
    revision,
    cam,
    decision,
    tempfile,
    Path,
)
from verify_011 import gerber, core, verify
from boards_012 import sealed, stress_check, industrial, SUPPLY, LOCK


def copper(name, resolution):
    shapes = []
    for row in gerber(Path(cam(name)) / "B_Cu.gbr", "Copper,L2,Bot"):
        obj, r = core(row)
        shapes.append(obj.buffer(r, quad_segs=resolution) if r else obj)
    return geo.union_all(shapes, grid_size=0.001)


def edges(folder):
    cases = ["edge-25", "edge-50", "edge-100"]
    images = {r: {n: copper(n, r) for n in cases} for r in (32, 128)}
    result = []
    for a, b in itertools.combinations(cases, 2):
        dest = folder / (a + "-" + b)
        review(
            op="review_report",
            base=side(a),
            candidate=side(b),
            out=dest.as_posix(),
            step_um=10,
            behavior=dict(out="OUT", start=1, stop=10000, points=101, absolute_v=1e-7),
        )
        data = load(dest / "review.json")
        area = review(
            op="geometry_diff",
            base=side(a),
            candidate=side(b),
            step_um=1,
            layer="B_Cu.gbr",
        )["files"]["B_Cu.gbr"]["area"]
        assert data["geometry"]["files"]["F_Cu.gbr"]["same_geometry_set"]
        assert (
            data["summary"]["same_schematic_inputs"]
            and data["behavior"]["verdict"] == "sampled_equivalent"
        )
        assert not any(
            c["object"].startswith(("position/", "route/", "place/"))
            for c in data["changes"]
        )
        independent = []
        for res, old in images.items():
            x, y = old[a], old[b]
            xor = x.symmetric_difference(y)
            z = dict(
                resolution=res,
                bounds_um=xor.bounds,
                before_mm2=x.area / 1e6,
                after_mm2=y.area / 1e6,
                added_mm2=y.difference(x).area / 1e6,
                removed_mm2=x.difference(y).area / 1e6,
                xor_mm2=xor.area / 1e6,
                retained_mm2=x.intersection(y).area / 1e6,
                components=[len(geo.get_parts(s)) for s in [x, y]],
                eroded_components=[len(geo.get_parts(s.buffer(-99.5))) for s in [x, y]],
            )
            independent.append(z)
        errors = {k: abs(area[k] - z[k]) for k in z if k.endswith("_mm2")}
        assert max(errors.values()) <= area["abs_error_bound_mm2"]
        assert (
            area["xor_mm2"] > 0
            and max(
                abs(left - right)
                for left, right in zip(area["sampled_bounds_um"], xor.bounds)
            )
            < 10
        )
        result.append(
            dict(
                source=[a, b],
                independent=independent,
                errors=errors,
                area={k: x for k, x in area.items() if k != "spans"},
                files=sha(dest / "review.json"),
                status=data["summary"],
            )
        )
    return result


def historical(n):
    root = Path("output")
    if n == "v09":
        board = next((root / "v0.9.0/sensor_gain").glob("*/source.board"))
        intent = load(board.parent.parent / "source.intent")
        intent.update(tolerance="corners", parts={"catalog": "qualified"})
        return dict(
            input=dict(
                source=board.read_text("utf8"),
                intent=intent,
                synthesis=LOCK,
                manufacturing=dict(supply=SUPPLY, quantity=100, profile="economy"),
            )
        )
    if n in ["v10", "v11"]:
        old = industrial(0)
        for k in ["freeze", "goals"]:
            old.pop(k)
        old["requirements"].pop("required_probes")
        if n == "v10":
            path = next((root / "v0.10.0/optimization/3").glob("*/source.board"))
            old["manufacturing"]["profile"] = "economy"
        else:
            path = root / "v0.11.0/industrial/source.board"
        old["source"] = path.read_text("utf8")
        return dict(input=old)
    return job(n)


def electrical(n, folder):
    p = historical(n)
    d = folder / n
    q = dict(op="revalidate", base=p, revision=revision(p), out=d.as_posix())
    review(**q)
    r = decision(d)
    h, s, e = sealed(d / "job")
    print(n, r["status"], r.get("error"), r.get("solver", {}).get("reason"), flush=True)
    a = (e.get("analysis") or {}).get("intent") or {}
    if not a:
        raise AssertionError(
            (n, r["status"], r.get("error"), e.get("error"), e.get("analysis"))
        )
    assert len(a["corners"]) == 32 and all(c["in_mask"] for c in a["corners"])
    stress = stress_check(s, a) if a.get("stress") else None
    count = s.get("trace", {}).get("channels")
    shared = a.get("shared_supply_reference_dc", [])
    if a["replicas"]:
        assert len(shared) == 8
        for row in shared:
            assert len(row["metrics"]) >= 3 + len(a["replicas"])
        for extra in a["replicas"]:
            assert len(extra["independent_dc_gain"]) == 32
            assert all(
                1.6 <= bias <= 1.7 and -2.18 <= gain <= -2.05
                for _, bias, gain in extra["independent_dc_gain"]
            )
    metrics = e["metrics"]
    data = dict(
        status=r["status"],
        metrics=metrics,
        shared=shared,
        channels=count,
        replicas=a["replicas"],
        scope="nominal DC, independent channel checks, primary stress only",
        nominal_corners=len(a["corners"]),
        independent_stress=stress,
        reference=(a.get("stress") or {}).get("reference"),
        stress_scope="primary"
        if stress
        else "no independent reference on this topology",
        binding={k: v["mpn"] for k, v in s["trace"]["parts"].items() if "mpn" in v},
        source_hash=sha(d / "job/job.json"),
        supply=s["process"].get("supply", {}).get("as_of"),
        failed=[
            x["id"] for x in e["constraints"] if x["hard"] and x["status"] != "pass"
        ],
    )
    if r["accepted"]:
        data["cam"] = verify(d / "cam")
        assert review(
            op="evidence",
            base=p,
            dir=d.as_posix(),
            trusted_digest=r["record"]["digest"],
        )["reused"]
    return data


def compare_channels():
    items = []
    for x, y in itertools.combinations(["adc-1", "adc-2", "adc-4"], 2):
        r = review(base=side(x), candidate=side(y), view="full")
        c = r["channels"]
        assert len(c["before"]["instances"]) == int(x[-1])
        assert len(c["after"]["instances"]) == int(y[-1])
        assert len(c["after"]["groups"]) == 1
        assert {"GND", "VCC", "VREF"} <= set(c["after"]["shared"])
        assert not r["summary"]["same_schematic_inputs"]
        changes = [
            v
            for v in r["changes"]
            if v["object"].startswith(
                ("channel/", "test/", "bom/", "metric/", "requirement/")
            )
        ]
        items.append(
            dict(
                source=[x, y],
                channels=c,
                summary=r["summary"],
                changes=changes,
                notes="user-requested scope analysis, unchanged primary does not qualify replicas",
            )
        )
    return items


def timeline():
    chain = [
        ("v09", historical("v09")),
        ("v10", historical("v10")),
        ("v11", "output/v0.11.0/industrial"),
        ("edge-100", side("edge-100")),
        ("stock-capacitor", side("stock-capacitor")),
    ]
    history = []
    for (n, x), (m, y) in itertools.pairwise(chain):
        r = review(base=x, candidate=y, view="full")
        history.append(
            dict(
                versions=[n, m],
                summary=r["summary"],
                diff=r["changes"],
                issues=r["issues"],
                validity=r["applicability"],
                equivalence=r["equivalence"],
                evidence=r["evidence"],
                economic_comparison="different scope or snapshot; no inferred saving",
                reason="observed comparison, not proof of ancestry",
            )
        )
    return history


def main():
    # Never overlay an existing review directory.
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        results = dict(
            edges=edges(root), channels=compare_channels(), timeline=timeline()
        )
        results["checks"] = {
            n: electrical(n, root)
            for n in [
                "v09",
                "v10",
                "v11",
                "edge-100",
                "stock-capacitor",
                "adc-1",
                "adc-2",
                "adc-4",
            ]
        }
        reports = OUT / "reports"
        for item in results["edges"]:
            name = "-".join(item["source"])
            dest = reports / name
            for f in (root / name).iterdir():
                if (dest / f.name).exists():
                    assert sha(dest / f.name) == sha(f), f
                else:
                    dest.mkdir(exist_ok=True, parents=True)
                    shutil.copyfile(f, dest / f.name)
        save(OUT / "engineering.json", results)


if __name__ == "__main__":
    main()
