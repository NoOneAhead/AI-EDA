"""One Windows executable for the archived regressions and latest review."""

import sys
from pathlib import Path

from common_024 import EXE, read, sha
from pipeline_047 import run as pipeline
from verify_041 import python
import contract_053
import release_052 as history

ROOT = Path("build/s54")
history.configure(ROOT)
PROJECT = history.OUT / "project54"


def controller_cases():
    python("test_mcu_supply_f0")
    python("test_mcu_load_053")
    python("test_mcu_partition_053")
    python("mcu_spread_test_053")
    python("test_feed_graph_054")
    python("test_transfer_check_054")
    python("test_mcu_demand_054")
    python("test_bias_return_054")
    python("test_regulator_budget_054")


def controller():
    controller_cases()
    from project_053 import project

    project(2, EXE.resolve(), PROJECT, generation=54)


def field():
    history.legacy.field()
    controller()


def verify_release(version, folder, generation):
    def verify_final(folder, inputs):
        live = contract_053.verify_report(
            contract_053.audit(folder, inputs, generation=generation),
            read(folder / "contract.json"),
            generation=generation,
        )
        if generation >= 57:
            from public_guard_057 import mutations

            controls = mutations(folder, live, generation=generation)
            assert len(controls["rejected"]) == 19
            save(folder / "score_controls.json", controls)
        return live

    from evidence_controls_053 import verify

    controls = verify(folder, generation=generation)
    assert len(controls["rejections"]) == 40
    from common_024 import save

    save(folder / "controls.json", controls)
    from assurance_054 import counterexamples

    extra = counterexamples(
        folder / "cold/initial/package", folder / "exposure", folder / "audit"
    )
    assert len(extra["rejected"]) == 16
    save(folder / "assurance.json", extra)
    history.gate(version, project=folder, checker=verify_final)
    v = read(folder / "contract.json")
    assert v["engine"] == sha(EXE)
    assert v["records"]["M11"]["status"] == "PASS"
    assert v["records"]["M09"]["evidence"]["nominal"] == "PASS"
    meshes = v["records"]["M04"]["evidence"]["grids"]
    assert len(meshes) == 2 and all(x["samples_min_uv"] >= 0 for x in meshes)
    assert all(x["max_difference_uv"] < 0.001 for x in meshes)
    assert all(x["separator"]["matrix"]["mandatory"] for x in meshes)
    assert read(folder / "audit/mcu_io.json")["search"]["verified_log"]


def gate(version="0.54.0"):
    verify_release(version, PROJECT, 54)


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
            "python -B experiments/release_054.py all|" + "|".join(actions)
        )
    if sys.argv[1] == "all":
        from verify_050 import check
        from verify_080 import decode

        assert callable(check) and callable(decode)
        pipeline(ROOT, "0.54.0", "release_054.py", gate)
    else:
        actions[sys.argv[1]]()
