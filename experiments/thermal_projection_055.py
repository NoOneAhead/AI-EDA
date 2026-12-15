"""Three source and copper projections on the same board at weak convection."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from common_024 import enc, run, save, sha
from thermal_corner_053 import bind
from thermal_gate_055 import need, sample, read


def control(q, answer, key):
    # A valid energy balance on another grid or load is insufficient.
    wrong = deepcopy(q)
    cond = wrong["conditions"]
    cond["h_w_m2k"] *= 1.25
    try:
        sample(q["board"], key, bind(wrong)["conditions"], answer)
    except ValueError:
        return "rejected"
    raise ValueError("accepted a different convection condition")


def survey(pkg, folder, engine, *, execute_with=None):
    """Rebuild every query. Two identical cases reuse the primary heat audit."""
    source = read(pkg / "source.json")
    receipt = read(pkg / "receipt.json")
    key = source["key"]
    board = source["board"]
    need(
        key == receipt["board"]
        and sha(pkg / "source.json") == receipt["entries"]["source.json"],
        "projection identity",
    )
    stress = max(
        source["physical"]["cases"],
        key=lambda row: sum(row["conditions"]["watts"].values()),
    )
    reuse = {
        (250, "slices"): folder.parent / "heat/6.json",
        (200, "slices"): folder.parent / "exposure/0/answer.json",
    }
    if execute_with is not None:
        need(sha(execute_with) == engine, "wrong thermal executable")
        folder.mkdir()
    data = []
    for pitch in (500, 250, 200):
        for model in ("point", "land", "slices"):
            c = dict(
                stress["conditions"],
                heat_model=model,
                pitch_um=pitch,
                plane_refinement=1,
                h_w_m2k=7,
            )
            q = dict(
                op="rail_audit", board=board, routes=source["routes"], conditions=c
            )
            bound = bind(q)
            path = reuse.get((pitch, model), folder / f"{model}_{pitch}.json")
            if execute_with is not None and path.parent == folder:
                save(path, run(bound, exe=execute_with, strict=False))
            result = read(path)
            values = sample(board, key, bound["conditions"], result)
            need(result["board"] == key, "wrong projection board")
            data.append(
                dict(
                    **values,
                    path=path.relative_to(folder.parent).as_posix(),
                    query_sha256=sha256(enc(bound)).hexdigest(),
                    answer_sha256=sha(path),
                    reused=path.parent != folder,
                    passed=result["ok"],
                    changed_h=control(q, result, key),
                )
            )
    shifts = []
    for i in range(0, len(data), 3):
        point, land, slices = data[i : i + 3]
        shifts.append(
            dict(
                pitch_um=point["pitch_um"],
                source_projection_k=land["rise_k"] - point["rise_k"],
                sheet_model_k=slices["rise_k"] - land["rise_k"],
                moved_hotspot=point["hotspot"][:2] != slices["hotspot"][:2],
            )
        )
    return dict(
        revision=receipt["revision"],
        board=key,
        engine=engine,
        routes_sha256=sha256(enc(source["routes"])).hexdigest(),
        method_sha256=sha(Path(__file__)),
        stress=stress["id"],
        data=data,
        changes=shifts,
        failed=[r["path"] for r in data if not r["passed"]],
        scope="Additional weak-convection sensitivity. Peak changes include hotspot motion. The land and slices models use identical pad power and different copper discretization.",
        measured=False,
        qualified=False,
    )
