"""Cold receipt and independent review of soldered and drilled assemblies."""

import sys
from pathlib import Path

from common_024 import EXE, read, save
from pipeline_047 import run as pipeline
from verify_041 import python
from release_054 import controller_cases, verify_release, history

ROOT = Path("build/s55")
history.configure(ROOT)
PROJECT = history.OUT / "project55"


def cases():
    controller_cases()
    for suite in (
        "mcu_accuracy",
        "header_supply",
        "drill",
        "m20_contact",
        "m20_pair",
        "thermal_gate",
    ):
        python("test_" + suite + "_055")


def controller():
    cases()
    from project_053 import project

    project(2, EXE.resolve(), PROJECT, generation=55)


def field():
    history.legacy.field()
    controller()


def gate(version="0.55.0"):
    check(version, PROJECT, 55)


def check(version, folder, generation):
    from mcu_smt_test_055 import verify

    projection = verify(
        Path("output/v0.54.0/project54/cold/initial/package"),
        Path("library/harwin_m20"),
    )
    assert projection["rotations"] == 4 and len(projection["rejected"]) == 16
    save(folder / "mounting_controls.json", projection)
    from assembly_guard_055 import verify as verify_drawing
    from cam_roles_055 import controls, read_roles
    from readback_034 import sha

    package = folder / "cold/initial/package"
    artwork = verify_drawing(package)
    assert len(artwork["rejected"]) == 16
    save(folder / "assembly_controls.json", artwork)
    checks = {n: controls(n) for n in (2, 4)}
    assert sum(len(r["accepted"]) for r in checks.values()) == 22
    assert sum(len(r["rejected"]) for r in checks.values()) == 36
    drawing = read(folder / "audit/origin.json")
    assert sum(code == "E_PROJECTION" for code in drawing["rejected"].values()) >= 23
    save(
        folder / "cam_roles.json",
        dict(
            controls=checks,
            files=read_roles(package / "cam"),
            receipt_sha256=sha((package / "receipt.json").read_bytes()),
            revision=drawing["revision"],
            scope="ML23 roles from the file set and any explicit declarations.",
        ),
    )
    verify_release(version, folder, generation)
    report = read(folder / "contract.json")
    records = report["records"]
    assert all(records[k]["status"] == "PASS" for k in ("M09", "M10", "M11"))
    assert not records["M09"]["evidence"]["unverified"]
    assert len(records["M02"]["evidence"]["mating_controls"]) == 12
    assert records["M05"]["evidence"]["spatial"]["revision"] == report["revision"]
    assert len(report["reinforcement"]["reroute"]["rejected"]) >= 6
    assert not report["regressions"]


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
            "python -B experiments/release_055.py all|" + "|".join(actions)
        )
    if sys.argv[1] == "all":
        from verify_050 import check
        from verify_080 import decode

        assert callable(check) and callable(decode)
        pipeline(ROOT, "0.55.0", "release_055.py", gate)
    else:
        actions[sys.argv[1]]()
