"""Independent observations for the same fitted controller and conductors."""

from pathlib import Path
import os
import sys
import subprocess
from common_024 import read, sha
from sheet_review import resolve
from sheet_review.plane import need


def summary(study):
    final = study["trials"][-1]
    eligible = final["eligible"]
    need(
        study["covered"] is eligible
        and study["chosen"] == (final["mode"] if eligible else None),
        "stale resolution",
    )
    return dict(
        chosen=study["chosen"],
        covered=eligible,
        reference=study["reference"],
        target_uv=study["target_uv"],
        attempted=[
            dict(
                mode=t["mode"],
                reason=t["reason"],
                upper_error_uv=[row["errors_uv"]["max_possible"] for row in t["grids"]],
            )
            for t in study["trials"]
        ],
        screens=[
            {
                k: r[k]
                for k in (
                    *(
                        ("graph_minimum_signed_uv", "graph_identity")
                        if "graph_identity" in r
                        else ()
                    ),
                    "pitch_um",
                    "nodes",
                    "observations",
                    "minimum_sample_uv",
                    "minimum_signed_uv",
                    "conflicts",
                    "pending",
                    "errors_uv",
                )
            }
            for r in final["grids"]
        ],
        domain=study["domain"],
    )


def extend(project, engine, execute, bind):
    import channel_run_059 as channel
    import rail_budget_059
    import mlcc_screen_059
    import clock_guard_059
    import clock_edge_059
    import clock_release_059
    import clock_match_059

    pkg = project / "cold/initial/package"
    receipt = sha(pkg / "receipt.json")
    work = project / "physical"
    report = resolve.review(project, engine, execute)
    need(report["receipt"] == receipt, "other board")
    bind("dc_resolution", report)
    directory = work / "accuracy"
    mesh = directory / f"mesh-{resolve.SIDES}.json"
    oracle = read(directory / "reference.json")
    budget = rail_budget_059.verify(
        pkg, mesh, oracle["refinements"][str(resolve.SIDES)]["matrix_artifact"]
    )
    need(
        budget["source"] == report["source"] and not budget["qualified"],
        "load evidence",
    )
    bind("ground_budget", budget)
    bind("leakage_screen", mlcc_screen_059.verify(pkg, report["source"]))
    folder = work / "channels"
    if execute is not None:
        result = channel.execute(pkg, folder, execute)
    else:
        result = channel.verify(pkg, folder)
    need(
        result["engine"] == engine and result == read(folder / "gate.json"),
        "unbound heat diagnostic",
    )
    bind("channel_detail", result)
    guard = clock_guard_059.generate(pkg, receipt)
    edge = clock_edge_059.generate(pkg, receipt)
    rise = clock_release_059.audit(pkg, receipt)
    bind("drive", guard)
    bind("clock_parts", clock_match_059.audit(pkg, receipt))
    bind("switched", edge)
    bind("release", rise)
    return dict(
        resolution=summary(report),
        ground_budget=dict(
            source=budget["source"],
            operating_upper_ma=budget["operating_upper_ma"],
            mesh=budget["mesh"],
            output_unknown=budget["output_unknown"],
        ),
        channels=result["comparison"],
        release=dict(
            status=rise["status"],
            identity=rise["identity"],
            pressure=[
                dict(
                    net=a["fitted"]["net"],
                    prior=a["prior_wide"],
                    same_receiver=a["release"]["wide_start_same_reference"],
                )
                for a in rise["lines"]
            ],
        ),
    )


def controls(project, exe):
    import channel_coupon_059
    import face_coupon_059
    import wall_coupon_059
    import clock_guard_controls_059
    import clock_edge_controls_059
    import test_clock_release_059

    pkg = project / "cold/initial/package"
    args = (pkg, sha(pkg / "receipt.json"))
    folder = project / "physical/accuracy"
    mesh = folder / f"mesh-{resolve.SIDES}.json"
    env = dict(
        os.environ,
        LOADS_PKG=str(pkg.resolve()),
        ORDERED_ACCURACY=str(folder.resolve()),
        ORDERED_PACKAGE=str(pkg.resolve()),
        MLCC_PACKAGE=str(pkg.resolve()),
        MLCC_SOURCE=sha(pkg / "source.json"),
        LOADS_MESH=str(mesh.resolve()),
        MESH_SHA=sha(mesh),
    )
    oracle = read(folder / "reference.json")
    need(
        env["MESH_SHA"] == oracle["refinements"][str(resolve.SIDES)]["matrix_artifact"],
        "mesh changed",
    )
    tests = [
        "test_channel_gate_059",
        "test_rail_budget_059",
        "test_mlcc_screen_059",
        "sheet_review.test_port_bound",
        "sheet_review.test_resolve",
        "sheet_review.test_ordered",
        "test_polar_omission_059",
        "test_polar_ports_059",
    ]
    if (folder / "polar").is_dir():
        env.update(
            POLAR_PROJECT=str(project.resolve()),
            POLAR_FOLDER=str((folder / "polar").resolve()),
        )
    subprocess.run(
        [sys.executable, "-B", "-m", "unittest", *tests], env=env, check=True
    )
    return dict(
        engine=sha(exe),
        mesh=sha(mesh),
        receipt=args[1],
        tests=tests,
        guard=clock_guard_controls_059.controls(*args),
        edge=clock_edge_controls_059.controls(*args),
        release=test_clock_release_059.audit(*args),
        face=face_coupon_059.verify(exe, Path(os.environ["AIEDA_058"])),
        wall=wall_coupon_059.review(exe, None),
        channels=channel_coupon_059.review(exe),
    )


def gate(project, exe):
    evidence = read(project / "physics_controls.json")
    report = read(project / "contract.json")
    live = report["records"]
    folder = project / "physical"
    study = read(folder / "dc_resolution.json")
    need(
        evidence["engine"] == report["engine"] == sha(exe)
        and evidence["receipt"]
        == study["receipt"]
        == sha(project / "cold/initial/package/receipt.json")
        and evidence["mesh"] == sha(folder / "accuracy" / f"mesh-{resolve.SIDES}.json"),
        "fresh controller evidence",
    )
    expected = summary(study)
    if report["diagnostics"]["schema"] == "ControllerEvidence/4":
        from controller_060 import margins
        from order_review_060 import bind

        signed = bind(project, study)
        need(
            signed == read(folder / "rail_order.json")
            and signed == report["diagnostics"]["conditional"]["rail_order"],
            "unbound pressure ordering",
        )
        expected = margins(expected, signed)
    need(
        expected == live["M04"]["evidence"]["resolution"] and study["covered"],
        "unresolved numerical accuracy",
    )
    need(
        len(evidence["guard"]["negative_controls"]) >= 6
        and len(evidence["edge"]["rejections"]) >= 9
        and evidence["release"]["closed_form_samples"] >= 1080
        and evidence["release"]["rejected"] >= 20,
        "clock control coverage",
    )
    need(
        evidence["face"]["legacy_checked"]
        and len(evidence["channels"]["cases"]) >= 4
        and len(evidence["channels"]["invalid"]) >= 13,
        "thermal control coverage",
    )
    need(
        live["M05"]["evidence"]["channels"]
        == read(folder / "channel_detail.json")["comparison"],
        "channel coverage",
    )
