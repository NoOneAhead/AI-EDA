"""One Windows executable for the archived regressions and latest review."""

import sys
from pathlib import Path

from common_024 import EXE, read, sha
from pipeline_047 import run as pipeline
from verify_041 import python
import contract_053
import release_052 as history

ROOT = Path("build/s53")
history.configure(ROOT)
PROJECT = history.OUT / "project53"


def controller():
    python("test_mcu_supply_f0")
    python("test_mcu_load_053")
    python("test_mcu_partition_053")
    python("mcu_spread_test_053")
    python("project_053", "--exe", EXE, "--project", "2", "--out", PROJECT)


def field():
    history.legacy.field()
    controller()


def gate(version="0.53.0"):
    def verify_final(folder, inputs):
        return contract_053.verify_report(
            contract_053.audit(folder, inputs), read(folder / "contract.json")
        )

    from evidence_controls_053 import verify

    controls = verify(PROJECT)
    assert len(controls["rejections"]) == 40
    from common_024 import save

    save(PROJECT / "controls.json", controls)
    history.gate(version, project=PROJECT, checker=verify_final)
    v = read(PROJECT / "contract.json")
    assert v["engine"] == sha(EXE)
    assert v["records"]["M11"]["status"] == "PASS"
    assert v["records"]["M09"]["evidence"]["nominal"] == "PASS"
    meshes = v["records"]["M04"]["evidence"]["grids"]
    assert len(meshes) == 2 and all(x["samples_min_uv"] >= 0 for x in meshes)
    assert all(x["max_difference_uv"] < 0.001 for x in meshes)
    assert read(PROJECT / "audit/mcu_io.json")["search"]["verified_log"]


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
            "python -B experiments/release_053.py all|" + "|".join(actions)
        )
    if sys.argv[1] == "all":
        from verify_050 import check
        from verify_080 import decode

        assert callable(check) and callable(decode)
        pipeline(ROOT, "0.53.0", "release_053.py", gate)
    else:
        actions[sys.argv[1]]()
