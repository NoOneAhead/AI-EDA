"""Read primary evidence, hash historical inputs, independently reconstruct currents and measurement paths."""

from field_026 import *
import validate_024 as prior
from cam_024 import audit
import subprocess, json, hashlib, sys

W = Path(os.environ.get("REPLAY26", "build/s26"))


def legacy():
    samples = {}
    for folder in [
        "B/tol-1",
        "C/tol-1",
        "C/optimized",
        "F/CSD18533Q5A-12",
        "F/CSD18534Q5A-24",
    ]:
        old = read(B / folder / "result.json")
        a = run(read(B / folder / "request.json"))
        assert (
            a["numeric"]["converged"] and a["outside_rating"] == old["outside_rating"]
        )
        changes = {}
        for k, x in old["metrics"].items():
            y = a["metrics"][k]
            if x != y:
                assert abs(x - y) <= (
                    2e-8 if k == "balance_rel" else 1e-6 * max(abs(x), 1e-8)
                )
                changes[k] = [x, y]
        samples[folder] = dict(
            key=a["key"], old_key=old["key"], metrics=a["metrics"], delta=changes
        )
    save(O / "legacy.json", samples)


def diagnostics():
    # Reconstruct the original multilayer via currents from polygonal sector areas.
    a = read(C / "hardware/0/cam/physical.json")
    v = read(O / "A/map.json")["result"]
    assert v["revision"] == read(C / "hardware/0/thermal.json")["revision"]
    p, j = np.load(O / "A/map.npz")["current_a_m2"].transpose(1, 0, 2)
    use = j[:, 2] != 0
    p, j = p[use], j[use]
    n = v["mesh"]["sectors"]
    rows = []
    for net, drills in a["drills"].items():
        for d in drills:
            r = d["bore"] / 2
            outer = r + d["wall"]
            nearby = np.linalg.norm(p[:, :2] * 1e6 - d["at"], axis=1) < outer
            for h in np.unique(p[nearby, 2]):
                indices = nearby & (p[:, 2] == h)
                assert indices.sum() == 2 * n
                area = 0.5 * n * np.sin(2 * np.pi / n) * (outer**2 - r * r) * 1e-12
                cur = np.mean(j[indices, 2]) * area
                rows.append(
                    dict(
                        net=net, z_m=h, center_um=d["at"], axes=d["kind"], current_a=cur
                    )
                )
    assert len(rows) * n * 2 == len(p)
    groups = []
    for net, h in sorted(set((a["net"], a["z_m"]) for a in rows)):
        r = [a["current_a"] for a in rows if (a["net"], a["z_m"]) == (net, h)]
        groups.append(
            dict(
                net=net,
                z_m=h,
                net_a=sum(r),
                forward_a=sum(x for x in r if x > 0),
                n=len(r),
                peak=max(map(abs, r)),
            )
        )
    assert max(abs(x["net_a"]) for x in groups) < 1e-6
    L = np.asarray(v["l_h"])
    R = np.asarray(v["r_ohm"])
    x = np.array([1, -0.2, 0.01, 0.001, 0.2])
    save(
        O / "A/continuity.json",
        dict(
            groups=groups,
            spans=rows,
            trial_a=x.tolist(),
            magnetic_j=0.5 * x @ L @ x,
            copper_w=x @ R @ x,
            min_eigen_h=min(np.linalg.eigvalsh(L)),
            min_eigen_ohm=min(np.linalg.eigvalsh(R)),
        ),
    )
    # Independent M and L reconstructions using the exported time axis.
    labels = ["base", read(O / "D/hardware.json")["selected"]]
    check = []
    for label in labels:
        root = O / "D" / label / "0"
        q = read(root / "request.json")
        v = read(root / "result.json")
        wave = np.load(root / "trace.npz")
        a = wave["power"]
        dt = np.diff(a[:, 0])
        ids = [4 * i + j for i in range(3) for j in range(3)]
        b = a[:, [7 + i * 10 + j for i in range(3) for j in range(3)]]
        for i in range(3):
            y = wave[f"f0_p{i}"]
            m = np.asarray(v["extraction"]["l_h"])[4 * i + 3, ids]
            derivative = -np.diff(b, axis=0) / dt[:, None] * m
            induced = np.sum(derivative, axis=1)
            spike = q["shunt_h"] * np.diff(a[:, 5 + 10 * i]) / dt
            assert np.allclose(y[:, 11], induced, rtol=1e-8, atol=1e-10)
            assert np.allclose(y[:, 12], spike, rtol=1e-8, atol=1e-10)
            check.append(
                dict(
                    label=label,
                    phase=i,
                    peak_inputs_v=np.max(abs(derivative), axis=0).tolist(),
                    pickup_mismatch_v=max(abs(y[:, 11] - induced)),
                    shunt_mismatch_v=max(abs(y[:, 12] - spike)),
                )
            )
    save(O / "D/contributions.json", check)


def acceptance():
    engine = sha(EXE)
    prior.WORK = W
    prior.OUT = W / "reg24"
    a = prior.history(engine)
    for n, total, path in [
        (24, 422, W / "reg24"),
        (25, 581, W / "reg25"),
        (26, None, O),
    ]:
        v = read(path / "cases.json")
        assert (
            v["engine"] == engine and not v["failures"] and v["total"] == len(v["rows"])
        )
        if total is not None:
            assert total == v["total"]
        else:
            assert v["total"] >= 400
        a["targeted"][n] = dict(total=v["total"], passed=v["total"])
    a.update(
        engine=engine,
        debug=prior.rust("debug"),
        release=prior.rust("release"),
        clippy="-D warnings",
        fmt="--all --check",
    )
    assert a["debug"] == a["release"] and "Finished" in (W / "clippy.log").read_text()
    route = read(O / "routing/stress.json")
    assert (
        route["engine"] == engine
        and route["high"]["passed"] >= 28
        and route["high"]["connected"] >= 6021
        and route["high"]["total"] == 6220
    )
    a["high"] = route["high"]
    heat = {}
    for key in ("fixed", "boundary", "independent", "cross"):
        study = read(O / f"history32/thermal-{key}.json")
        assert (
            study["engine"] == engine
            and study["passed"]
            and max(study["spread_k"]) <= 0.5
        )
        heat[key] = max(study["spread_k"])
    for pad, row in read(O / "C/grid.json").items():
        assert row["passed"] and row["span_k"] <= 0.5
        heat["C" + pad] = row["span_k"]
    a["thermal_k"] = heat
    m = read(O / "freeze-before.json")
    assert m == read(O / "freeze-after.json") and m["engine"] == engine
    for path, digest in m["files"].items():
        assert sha(path) == digest, path
    original = read(O / "baseline.json")
    assert (
        original["commit"].startswith("c297092")
        and original["engine"] == read(B / "inventory.json")["engine"]
    )
    for k, h in original["files"].items():
        if k not in ("Cargo.toml", "Cargo.lock") and not k.startswith(
            ("src/", "experiments/", "docs/")
        ):
            assert sha(k) == h, k
    for root in [
        C / "hardware/0",
        C / "hardware/1",
        C / "hardware/7",
        O / "D/base/hardware",
        O / "D/pcb4/hardware",
        O / "F",
    ]:
        assert audit(root / "cam") == read(root / "verified.json")
    screen = read(C / "screen.json")
    assert (
        sum(len(t["rows"]) for t in screen["trials"]) >= 100
        and screen["robust"] is not None
    )
    for i in screen["pareto"]:
        assert (C / f"check/{i}-{screen['trials'][i]['worst']}.json").exists()
    d = read(O / "D/hardware.json")
    assert len(d["rows"]) == 12
    for name in ["base", d["selected"]]:
        assert len(read(O / "D" / name / "static.json")["rows"]) == 180
        for j in range(6):
            r = read(O / f"D/{name}/{j}/result.json")
            assert r["numeric"]["converged"] and r["star_kcl_a"] < 1e-7
            assert len(r["sampling"]["filters"][0]["tests"]) == 18
    assert (
        read(O / "A/order.json")["engine"] == read(O / "bench.json")["engine"] == engine
    )
    save(O / "acceptance.json", a)


def inventory():
    files = {
        f.relative_to(O).as_posix(): sha(f)
        for f in sorted(O.rglob("*"))
        if f.is_file() and f.name != "inventory.json"
    }
    assert "review.html" in files and len(files) > 200
    save(O / "inventory.json", dict(engine=sha(EXE), files=files))
    print(len(files), "evidence files")


if __name__ == "__main__":
    for name in sys.argv[1:]:
        globals()[name]()
