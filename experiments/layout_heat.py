"""Optional CAM-derived numerical heat check, kept separate from fabrication.

The electrical loss map comes from the same executable. Reconstruct thermal
paths from actual Gerber and drill files, then change only area integration.
"""

from hashlib import sha256
from math import isfinite

from common_024 import enc, read, save, sha
import composition as api
import layout_quality
import module_capture
import module_heat
import module_screen

COUNTS = (8, 16, 32)


def checked_meshes(folder, package, mesh, *, edited=False):
    """A child inherits the grid spacings, never temperatures or copper."""
    live = read(package / "design.json")
    record = read(folder / "package/source.json")["thermal_sensitivity"]
    pitches = [r["pitch_um"] for r in record["rows"]]
    assert mesh["board"] == live["key"]
    grids = module_capture.mesh_rows(live, mesh, pitches)
    if not edited:
        for case in [record, *record.get("other_cases", [])]:
            for selected in case["rows"]:
                if "error" in selected:
                    continue
                row = grids[case["case"], selected["pitch_um"]]
                assert row["replay_agrees"] is True
                assert row["hotspot"][:2] == selected["hotspot"][:2]
                assert abs(selected["max_rise_k"] - row["max_rise_k"]) <= 1e-6
    return grids


def point(folder, package, live, index, grid, edited, exe):
    root, name = folder.parent, folder.name
    cost_path, loss = module_screen.reference_files(root, name, index, grid, edited)
    if exe is not None:
        # With a cached loss map this reruns the independent thermal solver.
        module_screen.reference_point(
            root,
            name,
            index,
            COUNTS,
            api,
            None if cost_path.exists() else exe,
            mesh=grid,
            edited=edited,
        )
    record = read(cost_path)
    assert record["case"] == index and record["loss_sha256"] == sha(loss)
    assert record["receipt_sha256"] == sha(package / "receipt.json")
    assert record["revision"] == read(package / "receipt.json")["revision"]
    case = live["mixed_cases"]["cases"][index]
    nominal = read(package / "review.json")["power"]["cases"][index]
    assert nominal["index"] == index
    conditions = case["conditions"]
    q = module_heat.request(live, index, grid or conditions)
    q["joule_map"] = True
    assert sha256(enc(q)).hexdigest() == record["input_sha256"]
    solved = record.get("solved", nominal["solved"])
    assert solved["board"] == live["key"] and solved["converged"]
    if grid is None:
        delta = module_screen.check_mixed_nominal(nominal["solved"], solved)
    else:
        assert all(
            solved[k] == grid[k]
            for k in (
                "hotspot",
                "max_rise_k",
                "pitch_um",
                "plane_refinement",
                "balance_w",
            )
        )
        delta = 0.0
    pitch = q["conditions"]["pitch_um"]
    limit = conditions["max_rise_c"]
    rows = record["rows"]
    assert tuple(r["subdivisions"] for r in rows) == COUNTS
    for r in rows:
        assert r["revision"] == record["revision"]
        assert r["board"] == r["trial_board"] == live["key"]
        assert r["pitch_um"] == pitch and isfinite(r["peak_k"])
        assert abs(r["balance_w"]) < 1e-7 and r["residual_inf"] < 1e-8
        assert r["within_rise_limit"] == (r["peak_k"] <= limit)
        assert r["same_cell"] == (r["hotspot"] == solved["hotspot"][:2])
        module_screen.close(r["peak_k"] - solved["max_rise_k"], r["delta_k"])
    first = rows[0]
    return dict(
        index=index,
        channel=case["channel"],
        corner=case["corner"],
        pitch_um=pitch,
        plane_refinement=q["conditions"]["plane_refinement"],
        nominal=grid is None,
        limit_k=limit,
        native_k=solved["max_rise_k"],
        replay_delta_k=delta,
        matched=first["same_cell"] and abs(first["delta_k"]) < 1e-5,
        rise_k=[r["peak_k"] for r in rows],
        hotspot=[r["hotspot"] for r in rows],
        residual_inf=max(r["residual_inf"] for r in rows),
        balance_w=max(abs(r["balance_w"]) for r in rows),
        input_sha256=record["input_sha256"],
        loss_sha256=record["loss_sha256"],
        reference_s=sum(r["seconds"] for r in rows),
        native_cost=record["cost"],
    )


def verdict(points):
    assert points
    if any(v > p["limit_k"] for p in points for v in [p["native_k"], *p["rise_k"]]):
        return "FAIL"
    return "screened" if all(p["matched"] for p in points) else "UNKNOWN"


def reference(folder, mesh, *, edited=False, exe=None):
    """Bind all nominal and replay cases. Never hide a failed integration behind a match."""
    package = folder / ("edit/cold" if edited else "package")
    dest = folder / ("edit/heat.json" if edited else "heat.json")
    index = layout_quality.checked(package)
    live = read(package / "design.json")
    freeze = read(folder.parent / "freeze.json")["frozen"]
    assert mesh["revision"] == index["revision"]
    assert mesh["executable"] == freeze["executable"]
    assert mesh["status"] == "screened"
    if exe is not None:
        assert api.fingerprint(exe) == freeze
    grids = checked_meshes(folder, package, mesh, edited=edited)
    trials = [(i, None) for i in range(len(live["mixed_cases"]["cases"]))]
    trials.extend((i, r) for (i, _), r in sorted(grids.items()))
    points = [point(folder, package, live, i, r, edited, exe) for i, r in trials]
    result = dict(
        revision=index["revision"],
        receipt_sha256=sha(package / "receipt.json"),
        executable=mesh["executable"],
        subdivisions=list(COUNTS),
        status=verdict(points),
        points=points,
        peak_k=max(max(p["rise_k"]) for p in points),
        native_calls=len(points),
        reference_solves=len(points) * len(COUNTS),
        measured=False,
        qualified=False,
        mesh_qualified=False,
        scope="CAM thermal network with shared native electrical losses and boundary conditions. No junction temperature or convergence claim.",
    )
    if exe is not None:
        assert api.fingerprint(exe) == freeze
        if not dest.exists():
            save(dest, result)
    assert result == read(dest)
    return result
