"""Reject altered archive claims even when the original manifest still exists."""

from copy import deepcopy
from pathlib import Path
import sys
from common_024 import read, save
from contract_053 import verify_report, cold_reply, edit_recipe, need
from check_mcu_export_053 import check_answer
from thermal_corner_053 import bind
from mcu_export_053 import generate


def verify(root, *, generation=53):
    rejected = {}

    def reject(kind, test):
        try:
            test()
        except ValueError as e:
            rejected[kind] = str(e)
        else:
            raise AssertionError("accepted " + kind)

    stored = read(root / "contract.json")
    live = {k: v for k, v in stored.items() if k != "rejections"}
    verify_report(live, stored, generation=generation)
    for key, value in dict(
        routes_sha256="0" * 64,
        groups={},
        paths={},
        production=True,
        certification=True,
        remaining=["bogus"],
        counts={"bogus": 1},
        rejections={},
    ).items():
        changed = dict(stored, **{key: value})
        reject(key, lambda: verify_report(live, changed, generation=generation))

    initial = root / "cold/initial/package"
    idx = read(initial / "receipt.json")
    for record, name in zip(
        read(root / "cold/cold.json")["runs"], ("initial", "repeat"), strict=True
    ):
        reply = read(root / "cold" / name / "stdout.json")
        cold_reply(reply, record, idx)
        for k, v in dict(
            ok=False,
            written=False,
            board="0" * 64,
            revision="0" * 64,
            measured=True,
            qualified=True,
            production=True,
            status="pass",
            signal_check={},
            receipt=dict(reply["receipt"], power={"ok":False, "cases":[]}),
            evidence_gaps=["foreign"],
        ).items():
            reject(
                name + "_" + k, lambda: cold_reply(dict(reply, **{k: v}), record, idx)
            )

    branch = root / "branch"
    recipe = read(branch / "replay.json")
    packet = (
        read(branch / "summary.json"),
        read(branch / "cold/receipt.json"),
        read(initial.parent / "input.json"),
        stored["records"]["M12"]["evidence"],
    )
    edit_recipe(recipe, *packet)
    for k, v in dict(op="wrong_replay", package={}, expected="0" * 64).items():
        reject("branch_" + k, lambda: edit_recipe(dict(recipe, **{k: v}), *packet))
    src, design = read(initial / "source.json"), read(initial / "design.json")
    key = idx["board"]
    for mode, leaf in enumerate(("", "export")):
        q = bind(generate(src, design, 7, 200, 1)[mode])
        first, last = (root / "exposure" / n / leaf for n in ("0", "3"))
        need(read(first / "request.json") == q, "wrong fixture")
        answer = read(first / "answer.json")
        check_answer(q, answer, key)
        reject(
            f"convection_{mode}",
            lambda: check_answer(q, read(last / "answer.json"), key),
        )
        false = deepcopy(answer)
        false["terminals"][0]["drop_margin_mv"] = -1e6
        false.update(ok=False, status="limit_exceeded")
        reject(f"rail_{mode}", lambda: check_answer(q, false, key))
    c = read(root / "heat/summary.json")["basis"]
    q = bind(
        dict(
            op="rail_audit",
            board=src["board"],
            routes=src["routes"],
            conditions=dict(
                c, pitch_um=250, heat_model="slices", plane_refinement=1, h_w_m2k=7
            ),
        )
    )
    check_answer(q, read(root / "heat/6.json"), key)
    for n in (0, 2, 4):
        reject(f"heat_{n}", lambda: check_answer(q, read(root / f"heat/{n}.json"), key))
    return dict(board=idx["board"], revision=idx["revision"], rejections=rejected)


if __name__ == "__main__":
    root = Path(sys.argv[1])
    name = root.name.removeprefix("project")
    generation = int(sys.argv[2]) if len(sys.argv) > 2 else int(name) if name.isdecimal() else 53
    result = verify(root, generation=generation)
    save(root / "controls.json", result)
    print(len(result["rejections"]), "evidence substitutions rejected")
