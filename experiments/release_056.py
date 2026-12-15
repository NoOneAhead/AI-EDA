"""Rebuild and cross-check the same fitted design for every controller analysis."""

from pathlib import Path
import sys

from common_024 import EXE, read, save, sha
from pipeline_047 import run as pipeline
from verify_041 import python
from release_055 import cases, check, history

ROOT = Path("build/s56")
history.configure(ROOT)
PROJECT = history.OUT / "project56"


def controller():
    from project_053 import project
    from refined_coupon_056 import sweep

    cases()
    python("test_surface_056")
    python("test_enclosure_056")
    project(2, EXE.resolve(), PROJECT, generation=56)
    python("test_mcu_leakage_056", PROJECT / "cold/initial/package")
    save(PROJECT / "coupon.json", sweep(EXE, True))
    from fit_controls_056 import negative

    guards = negative(
        EXE,
        PROJECT / "cold/initial/package/source.json",
        PROJECT / "physical/supply/trials.json",
    )
    assert len(guards["rejected"]) == 17
    save(PROJECT / "fit_controls.json", guards)


def field():
    history.legacy.field()
    controller()


def gate(version="0.56.0"):
    check(version, PROJECT, 56)
    report = read(PROJECT / "contract.json")
    records = report["records"]
    controls = read(PROJECT / "coupon.json")
    assert controls["executable_sha256"] == sha(EXE)
    assert len(controls["rejected"]) == 16
    assert {c["pitch_um"] for c in controls["cases"]} == {100, 125, 200, 250, 500}
    assert all(c["field_error_k"] < 1e-5 for c in controls["cases"])
    folder = PROJECT / "physical"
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
    for t in read(folder / "alternate.json")["trials"]:
        if t["connectivity"]["open"]:
            assert t["status"] == "FANOUT_INCOMPLETE" and t["final"] is None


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
            gate,
        )
    }
    if not __debug__ or len(sys.argv) != 2 or sys.argv[1] not in (*actions, "all"):
        raise SystemExit(
            "python -B experiments/release_056.py all|" + "|".join(actions)
        )
    if sys.argv[1] == "all":
        from verify_050 import check as verify
        from verify_080 import decode

        assert callable(verify) and callable(decode)
        pipeline(ROOT, "0.56.0", "release_056.py", gate)
    else:
        actions[sys.argv[1]]()
