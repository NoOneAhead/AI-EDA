"""Rebuild an independent sheet reference and compare two native discretizations."""

import argparse
from fractions import Fraction as F
import subprocess
from pathlib import Path
import numpy as np
from common_024 import read, save, sha, enc
from mcu_matrix_055 import observations
from .plane import need
from .board import numerical, assemble, native
from .intervals import sweep
from .port_faults import controls as port_faults
from .rational import Exact
from .port_bound import assemble as bounded, rounded


def span_width(spans):
    return rounded(max(F(float(b)) - F(float(a)) for a, _, b in spans.values()), True)


def point(src, ref, answer):
    solved = native(answer, ref)
    return {
        k: float(z[1])
        for k, z in sweep(
            src, {n: dict(ids=ref[n]["ids"], lo=v, hi=v) for n, v in solved.items()}
        ).items()
    }


def deviations(span, observed):
    need(observed.keys() == span.keys(), "observation set")

    def bounds(k):
        a, c, b = (F(float(v)) for v in span[k])
        x = F(float(observed[k]))
        need(a <= c <= b, "reference bounds")
        return (
            rounded(max(F(), a - x, x - b), False),
            float(abs(c - x)),
            rounded(max(x - a, b - x), True),
        )

    vals = {k: bounds(k) for k in observed}
    peak = np.amax(list(vals.values()), axis=0)
    return dict(
        min_possible=float(peak[0]),
        midpoint=float(peak[1]),
        max_possible=float(peak[2]),
        limiting=max(vals, key=lambda k: vals[k][2]),
    )


def alternate(exe, q, path):
    raw = enc(dict(q, circular_land=True))
    res = subprocess.run([exe, "hdi", "-"], input=raw, capture_output=True, timeout=480)
    need(res.returncode == 0, ("native", res.stdout[:180]))
    path.mkdir()
    (path / "answer.json").write_bytes(res.stdout)
    (path / "request.json").write_bytes(raw)
    return read(path / "answer.json")


def check_answer(src, answer, h, circular):
    need(
        answer["board"] == src["key"]
        and not answer["measured"]
        and not answer["qualified"]
        and answer.get("circular_land", False) is circular
        and answer["pitch_um"] == h
        and answer["copper_c"] == 75
        and answer["plane_refinement"] == 4
        and not answer["contact_retries"],
        "mesh identity",
    )
    for name, dom in answer["conductors"].items():
        need(0 <= dom["residual_a"] < 1e-7, "native residual")
        if name in src["board"]["planes"].values():
            p = dom["plane"]
            need(
                p["minimum_pitch_um"] * 4 == h
                and (p.get("tap_model") == "line_circle_intersection") == circular,
                "land boundary",
            )


def candidate_values(src, q, result, target, engine):
    from mcu_supply_f0 import audit
    from mcu_load_053 import envelope
    from mcu_matrix_055 import fingerprint

    item = audit(src, result)
    dc = envelope(src, result)
    refs = dict(
        request_sha256=sha(target / "request.json"),
        routes_sha256=fingerprint(src["routes"]),
        matrix_sha256=sha(target / "answer.json"),
    )
    item.update(**refs, engine=engine)
    dc.update(
        **refs,
        exe_sha256=engine,
        refine=q["plane_refinement"],
        contact_refine_max=q["contact_refine_max"],
        nodes=sum(v["nodes"] for v in result["conductors"].values()),
    )
    need(max(dc["residual_a"], item["residual_a"]) < 1e-7, "candidate residual")
    save(target / "report.json", item)
    save(target / "dc.json", dc)
    return observations(src, dc, item), dc, item["conflicts"]


def verdict(stages, index, spans):
    # Report the independent result even when the candidate cannot advance.
    # The threshold selects a numerical discretization only. It cannot
    # qualify the copper conductivity, package, load or the regulator.
    ordered = list(stages.values())
    final = ordered[-1]
    flags = {}
    for mode in ("base", "circle"):
        grids = final["errors_uv"][mode]["grids"]
        flags[mode] = dict(
            overlap_free=final["errors_uv"][mode]["separated"],
            within_one_uv=max(v["max_possible"] for v in grids.values()) <= 1,
            finest_within_one_uv=grids["400"]["max_possible"] <= 1,
            nonnegative=all(
                r[mode][k] >= 0
                for r in index.values()
                for k in spans
                if k.startswith(("margin/", "differential/"))
            ),
        )
    advantage = all(
        final["errors_uv"]["circle"]["grids"][h]["max_possible"]
        < final["errors_uv"]["base"]["grids"][h]["min_possible"]
        for h in ("400", "500")
    )
    choose = (
        flags["circle"]["overlap_free"]
        and flags["circle"]["finest_within_one_uv"]
        and flags["circle"]["nonnegative"]
        and advantage
        and not final["open_signs"]
    )
    return dict(
        screens=flags,
        improvement_resolved=advantage,
        recommendation="circular_land_at_400" if choose else None,
        model_qualified=False,
        adopted=False,
        scope="1 uV engineering resolution screen at the finer pitch. No board qualification.",
    )


def compare(project, work, exe):
    src_path = project / "cold/initial/package/source.json"
    src = read(src_path)
    receipt = read(src_path.parent / "receipt.json")
    engine = sha(exe)
    need(sha(src_path) == receipt["entries"]["source.json"], "package drift")
    loads = read(project / "loads.json")
    need(loads["source_sha256"] == sha(src_path), "other board")
    stages = {}
    from .test_polynomial import controls as polynomial_checks

    index = {}
    intersection = {}
    for sides in [32, 64, 96, 128]:
        numerical(project, work, sides)
        file = work / f"mesh-{sides}.json"
        item = read(file)
        need(item["source"] == sha(src_path) and item["n"] == sides, "stale mesh")
        ports = {}
        model = bounded(src, item["planes"], 75, audit=ports)
        if not index:
            fault_checks = port_faults(src, model)
            for dc in loads["dc"]:
                pitch = dc["grid_um"]
                need(pitch in (500, 400) and pitch not in index, "grid")
                base = project / str(pitch)
                q = read(base / "request.json")
                need(
                    dc["matrix_sha256"] == sha(base / "answer.json")
                    and dc["request_sha256"] == sha(base / "request.json")
                    and q
                    == dict(
                        op="rail_envelope",
                        board=src["board"],
                        routes=src["routes"],
                        domains=src["supply_audit"]["domains"],
                        copper_c=75.0,
                        max_drop_fraction=0.015,
                        pitch_um=pitch,
                        plane_refinement=4,
                        contact_refine_max=5,
                        detail=True,
                        matrices=True,
                    ),
                    "unbound base",
                )
                need(dc["exe_sha256"] == engine, "executable changed")
                obs = observations(src, dc, read(base / "report.json"))
                original = read(base / "answer.json")
                check_answer(src, original, pitch, False)
                rebuild = point(src, model, original)
                need(rebuild.keys() == obs.keys(), "missing transfer")
                err = max(abs(obs[k] - rebuild[k]) for k in obs)
                need(err < 1e-5, "independent support discrepancy")
                target = work / str(pitch)
                result = alternate(exe, q, target)
                need(
                    read(target / "request.json") == dict(q, circular_land=True),
                    "candidate binding",
                )
                check_answer(src, result, pitch, True)
                circle, candidate, conflicts = candidate_values(
                    src, q, result, target, engine
                )
                direct = point(src, model, result)
                need(
                    set(direct) == set(obs) == set(circle), "candidate channel mismatch"
                )
                delta = max(abs(direct[k] - circle[k]) for k in direct)
                need(delta < 1e-5, "candidate transfer mismatch")
                index[pitch] = dict(
                    base=obs,
                    circle=circle,
                    candidate_reconstruction_uv=delta,
                    candidate_nodes=candidate["nodes"],
                    candidate_conflicts=conflicts,
                    reconstruction_uv=err,
                    base_matrix=dc["matrix_sha256"],
                    circle_matrix=sha(target / "answer.json"),
                    candidate_request=sha(target / "request.json"),
                    nodes=dc["nodes"],
                )
                print("grid", pitch, err, len(obs), flush=True)
            need(set(index) == {400, 500}, "required grids")
        original_fem = assemble(
            src,
            {
                net: {name: dict(z=entry["initial"]) for name, entry in data.items()}
                for net, data in item["planes"].items()
            },
            75.0,
        )
        linear = sweep(src, original_fem, structural=True)
        raw = sweep(src, model, kind=Exact)
        spans = sweep(src, model, structural=True, kind=Exact)
        need(
            set(index) == {500, 400}
            and len(spans) == len(raw)
            and all(raw[k][0] <= x[0] <= x[2] <= raw[k][2] for k, x in spans.items()),
            "cut outside enclosure",
        )
        missing = [
            k
            for k, v in spans.items()
            if k.startswith(("margin/", "differential/")) and v[0] < 0
        ]
        for k, (lo, mid, hi) in spans.items():
            low, high = intersection.get(k, (lo, hi))
            need(max(lo, low) <= min(hi, high), ("inconsistent meshes", k))
            intersection[k] = [max(low, lo), min(high, hi)]
        growth = {}
        for mode in ("base", "circle"):
            errors = {str(h): deviations(spans, val[mode]) for h, val in index.items()}
            growth[mode] = dict(
                grids=errors,
                separated=bool(
                    errors["400"]["max_possible"] < errors["500"]["min_possible"]
                ),
            )
        stages[str(sides)] = dict(
            ports=ports,
            uncorrected_span_uv=max(v[2] - v[0] for v in linear.values()),
            witnesses={
                net: {
                    key: {k: v for k, v in val.items() if k not in ("z", "initial")}
                    for key, val in pair.items()
                }
                for net, pair in item["planes"].items()
            },
            errors_uv=growth,
            matrix_artifact=sha(file),
            open_signs=missing,
            raw_vdda_uv={
                k: v.tolist() for k, v in raw.items() if k.startswith("margin/vdda/")
            },
            vdda_uv={
                k: v.tolist() for k, v in spans.items() if k.startswith("margin/vdda/")
            },
            max_span_uv=span_width(spans),
        )
        print(sides, stages[str(sides)]["max_span_uv"], growth["circle"], flush=True)
    need(sha(exe) == engine, "executable drift")
    return dict(
        engine=engine,
        package_sha256=sha(src_path.parent / "receipt.json"),
        loads_sha256=sha(project / "loads.json"),
        procedures={
            p.name: sha(p) for p in sorted(Path(__file__).parent.glob("*.py"))
        },
        revision=receipt["revision"],
        source=sha(src_path),
        layers=src["board"]["planes"],
        grids=index,
        refinements=stages,
        finest_uv={k: v.tolist() for k, v in spans.items()},
        controls=controls(),
        port_controls=fault_checks,
        independent_samples=polynomial_checks(),
        decision=verdict(stages, index, spans),
        qualified=False,
        scope="Numerical review of the assumed strip model only. Polygonal P1 and CR, quadratic edge corrections, integer flux and outward energy estimates. Ideal equipotential disks, 75 C uniform copper, strip centerlines, pressure cases. No package, ramp or independent operating certificate.",
    )


def controls():
    from .components import passive
    from .cuts import partitions
    from .disk_fast import mesh
    from .plane import Sheet
    from .intervals import Pressure

    bad = []

    def reject(k, fn):
        try:
            fn()
        except ValueError:
            bad.append(k)
        else:
            raise AssertionError(k)

    for name, m in [
        ("shape", [[1]]),
        ("active", -np.eye(2)),
        ("asymmetry", [[1, 0.0002], [0.0, 1]]),
        ("singular", np.ones((2, 2))),
        ("nan", [[float("nan"), 0], [0, 1]]),
    ]:
        reject(name, lambda: passive(m, 2))
    case = dict(supply_audit={})
    model = dict(ids=["a", "b"], lo=np.array([[0.00109]]), hi=np.array([[0.00091]]))
    reject("inverted", lambda: Pressure(case, {"V": model}, {}))
    reject(
        "overlap",
        lambda: mesh(
            Sheet((1000, 1000), 0, (), ((150, 150, 100), (210, 150, 100))), 16, 50, True
        ),
    )
    reject(
        "budget",
        lambda: mesh(
            Sheet((500000, 500000), 0, (), ((150, 150, 100), (210, 150, 100))),
            16,
            1,
            True,
        ),
    )
    pins = dict(A=0, B=1, C=2)
    before = partitions({0: {1}, 1: {0, 2}, 2: {1}}, pins)
    after = partitions({0: {1, 2}, 1: {0, 2}, 2: {0, 1}}, pins)
    key = ("B", "C", "A", "B")
    need(key in before and key not in after, "articulation invalidated")
    return bad + ["bypass_added"]


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("project", "work", "exe", "out"):
        cli.add_argument(key, type=Path)
    args = cli.parse_args()
    args.work.mkdir(parents=True)
    save(args.out, compare(args.project, args.work, args.exe.resolve()))
