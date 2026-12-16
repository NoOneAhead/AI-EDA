"""Rebuild the extra heat and clock requests from the same reviewed spread branch."""

from argparse import ArgumentParser
from pathlib import Path
from common_024 import EXE, read, save, sha, run
from fit_fab_057 import digest
from thermal_corner_053 import bind
from thermal_gate_055 import need


def requests(src, q, candidate):
    pressure = max(
        (row["conditions"] for row in src["physical"]["cases"]),
        key=lambda c: sum(c["watts"].values()),
    )
    expected = dict(
        pressure, pitch_um=200, heat_model="slices", h_w_m2k=6, plane_refinement=1
    )
    need(
        q["op"] == "thermal_spread"
        and q["conditions"] == expected
        and q["board"] == src["board"]
        and q["routes"] == src["routes"]
        and candidate["initial"] == digest(src["routes"])
        and candidate["board"] == src["key"]
        and candidate["final"] == digest(candidate["routes"])
        and candidate["ok"] is True
        and candidate["final_checked"] == 3
        and not candidate["qualified"],
        "unbound thermal search",
    )
    copper = dict(board=src["board"], routes=candidate["routes"])

    def heat(c):
        return dict(op="rail_audit", **copper, conditions=c, detail=True)

    for h in (6, 7):
        for pitch in (100, 125):
            yield (
                f"slices-{pitch}-{h}-1",
                heat(dict(expected, h_w_m2k=h, pitch_um=pitch)),
            )
    wall = dict(face_copper=True, wall_anchor=True)
    for name, pitch, opts in (
        ("flux-200-6-1", 200, dict(flux_parents=386)),
        (
            "rebuild-200-6-1",
            200,
            dict(**wall, channel_parents=1, rebuild_channels=True),
        ),
        ("face-flux-200", 200, dict(**wall, flux_parents=386)),
        ("face-flux-250", 250, dict(**wall, flux_parents=386)),
    ):
        yield (
            name,
            bind(heat(dict(expected, heat_model="refined", pitch_um=pitch, **opts))),
        )
    config = src["timing"]["conditions"]
    inputs = {k: config[k] for k in ("anchor", "er", "ambient_c", "test", "bus_pf")}
    for gain in (10.0, 20.0):
        yield (
            f"clock-{gain}",
            dict(
                **inputs,
                op="clock_margin",
                design=dict(**copper, key=src["key"], schematic=src["schematic"]),
                contract=True,
                detail=True,
                shunt_pair=dict(
                    assumed_gm_max_ms=gain,
                    skew_pf=1.0,
                    mutual_max_pf=3.0,
                    assumed_rf_min_ohm=2e5,
                ),
            ),
        )


def check(project, proof, folder, execute):
    src = read(project / "cold/initial/package/source.json")
    root = project / "physical/controls/spread/parent"
    candidate = read(root / "answer.json")
    need(
        proof["candidate"] == candidate["final"]
        and proof["original"] == candidate["initial"],
        "wrong study",
    )
    if execute:
        need(
            not folder.exists() and sha(EXE) == proof["cold"],
            "fresh folder and matching Windows binary required",
        )
    expected = {
        name: row
        for lane in ("C", "D")
        for name, row in proof["studies"][lane]["scenarios"].items()
    }
    expected.update(
        {f"face-flux-{row['pitch_um']}": row for row in proof["face_wall_flux"]["rows"]}
    )
    done = {}
    for name, query in requests(src, read(root / "request.json"), candidate):
        entry = expected[name]
        need(
            digest(query) == entry.get("input", entry.get("request")),
            "different physical query " + name,
        )
        path = folder / name
        if execute:
            save(path / "request.json", query)
            save(path / "answer.json", run(query, strict=False, exe=EXE))
        need(read(path / "request.json") == query, "changed file")
        need(
            sha(path / "answer.json") == entry.get("win", entry.get("windows")),
            "response changed " + name,
        )
        v = read(path / "answer.json")
        if v.get("status") == "error":
            need(v["error"] == entry["rejected"], "different refusal")
        elif query["op"] == "rail_audit":
            need(
                v["converged"] and abs(v["balance_w"]) < 1e-7 and not v["qualified"],
                "invalid heat response",
            )
            if query["conditions"].get("rebuild_channels"):
                need(
                    v["status"] == entry["solver_status"] == "refinement_unavailable"
                    and v["ok"] is entry["screened"] is False
                    and not v["channel_refinement"]["applied"]
                    and entry["excluded_from_refined"] is True,
                    "unavailable channel cannot count as a refined result",
                )
            else:
                need(
                    v["ok"]
                    and v["flux_refinement"]["selected"]
                    == query["conditions"]["flux_parents"],
                    "missing flux refinement",
                )
        else:
            need(
                v["decision"] == entry["choice"]
                and not v["applied"]
                and not v["qualified"],
                "clock decision changed",
            )
        done[name] = v.get("status", v.get("decision"))
    need(done.keys() == expected.keys(), "incomplete study")
    return done


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument(
        "--replay",
        action="store_true",
        help="check an existing cold run without executing the engine",
    )
    args = parser.parse_args()
    print(
        check(
            args.release / "project60",
            read(args.release / "independent/revised.json"),
            args.folder,
            not args.replay,
        )
    )
