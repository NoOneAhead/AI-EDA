"""Rebuild and cross-check the same fitted design for every controller analysis."""

from pathlib import Path
import sys
import os
import subprocess

from common_024 import EXE, read, save, sha
from pipeline_047 import run as pipeline
from verify_041 import python
from release_055 import cases, check, history

ROOT = Path("build/s57")
history.configure(ROOT)
PROJECT = history.OUT / "project57"


def controller():
    from project_053 import project

    cases()
    python("test_surface_056")
    python("test_enclosure_056")
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "unittest",
            "discover",
            "-s",
            "experiments/bank_pressure",
            "-t",
            "experiments",
        ],
        check=True,
    )
    project(2, EXE.resolve(), PROJECT, generation=57)
    controls()


def controls():
    from refined_coupon_056 import sweep

    python("test_mcu_probe_057", PROJECT / "cold/initial/package/source.json")
    python(
        "test_mcu_limiter_057",
        PROJECT / "cold/initial/package/source.json",
        PROJECT / "physical/supply/network/trials.json",
        Path("library/mcu_fit56/parts.json"),
    )
    import flux_coupon_057
    import flux_limits_057

    save(
        PROJECT / "flux_coupon.json",
        flux_coupon_057.verify(EXE, Path(os.environ["AIEDA_056"])),
    )
    save(PROJECT / "flux_limits.json", flux_limits_057.verify(EXE))
    python("test_mcu_leakage_056", PROJECT / "cold/initial/package")
    save(PROJECT / "coupon.json", sweep(EXE, True))
    from fit_controls_056 import negative

    guards = negative(
        EXE,
        PROJECT / "cold/initial/package/source.json",
        PROJECT / "physical/supply/network/trials.json",
    )
    assert len(guards["rejected"]) == 17
    save(PROJECT / "fit_controls.json", guards)


def field():
    history.legacy.field()
    controller()


def gate(version="0.57.0"):
    check(version, PROJECT, 57)
    report = read(PROJECT / "contract.json")
    records = report["records"]
    controls = read(PROJECT / "coupon.json")
    assert controls["executable_sha256"] == sha(EXE)
    assert len(controls["rejected"]) == 16
    assert {c["pitch_um"] for c in controls["cases"]} == {100, 125, 200, 250, 500}
    assert all(c["field_error_k"] < 1e-5 for c in controls["cases"])
    folder = PROJECT / "physical"
    assert len(read(PROJECT / "score_controls.json")["rejected"]) == 19
    controls = read(folder / "branch_controls.json")
    assert len(controls["controls"]) == 23 and len(controls["thermal_controls"]) == 18
    diags = report["diagnostics"]
    assert diags == read(folder / "summary.json")
    assert (
        diags["engine"] == report["engine"] and diags["revision"] == report["revision"]
    )
    assert (
        records["M07"]["evidence"]["service_audit"]
        == read(folder / "service.json")["scopes"]
    )
    assert len(read(folder / "service.json")["rejected"]) == 22
    interface = read(folder / "interface.json")
    assert len(interface["rejected"]) == 20
    assert interface["board_pin_legend_checked"] and not interface["socket_installed"]
    assert records["M08"]["evidence"]["contact_audit"]["corners"] > 0
    assert all(len(r["controls"]) == 12 for r in read(folder / "mesh.json")["data"])
    assert records["M02"]["evidence"]["mating"]["stack"]["guaranteed"] is False
    field = read(folder / "transport.json")
    assert all(len(r["controls"]) == 24 and r["selected"] > 0 for r in field["data"])
    coupon = read(PROJECT / "flux_coupon.json")
    assert coupon["engine"] == sha(EXE) and coupon["legacy_compared"]
    assert coupon["field_error_k"] < 1e-5 and coupon["selected"] == 72
    assert read(PROJECT / "flux_limits.json")["full"]["selected"] == 0
    clk = read(folder / "clock_replay.json")
    assert len(clk["integrated_rejections"]) == 25
    assert records["M07"]["evidence"]["clock_subject"] == clk["result"]["summary"]
    assert records["M03"]["evidence"]["probe_profile"] == read(folder / "probe.json")
    change = read(folder / "alternate.json")
    proof = change["numerical"]
    cases = len(change["trials"])
    assert not change["adopted"] and cases > 0
    assert proof["cases"] == proof["analyzed"] == proof["two_grid_cut_count"] == cases
    assert proof["matrix_replays"] == 2 * cases
    assert all(
        row["repair"]["projection"] == "WITHIN_DECLARED_PROJECTION"
        for row in change["fabrication"]["results"]
    )
    for t in change["trials"]:
        assert (
            t["status"] == "ROUTED_GEOMETRY_ONLY"
            and t["final"]["status"] == "CONNECTED"
        )
        assert not t["repair"]["aperture_rollback"] and len(t["repair_controls"]) == 9
        assert not t["connectivity"]["open"]


if __name__ == "__main__":
    actions = {
        f.__name__: f
        for f in (
            history.legacy.old.history,
            history.features,
            history.delivery,
            history.matrices,
            history.precision,
            history.legacy.old.ports,
            field,
            controller,
            controls,
            gate,
        )
    }
    if not __debug__ or len(sys.argv) != 2 or sys.argv[1] not in (*actions, "all"):
        raise SystemExit(
            "python -B experiments/release_057.py all|" + "|".join(actions)
        )
    if sys.argv[1] == "all":
        from verify_050 import check as verify
        from verify_080 import decode

        assert callable(verify) and callable(decode)
        pipeline(ROOT, "0.57.0", "release_057.py", gate)
    else:
        actions[sys.argv[1]]()
