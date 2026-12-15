"""Independent integrity checks on the actual manufacturing and heat artifacts."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from common_024 import read
from contract_051 import need


def manufacturing(package, stored, window):
    import mcu_fab_053 as fab
    import mcu_window_053 as review

    with TemporaryDirectory() as path:
        fresh = fab.mutations(package, Path(path))
    live = review.audit(package, mutate=True)
    return compare_controls(stored, window, fresh, live)


def compare_controls(stored, window, fresh, live):
    need(stored["counterexamples"] == fresh, "stale fabrication controls")
    for key in ("process", "probe"):
        need(
            live[key]["mutations"] == window[key]["mutations"],
            "stale " + key + " controls",
        )
    need(
        live["probe"]["supplemental_negative_fixtures"]
        == window["probe"]["supplemental_negative_fixtures"],
        "stale fixture examples",
    )
    return dict(
        fabrication=fresh["rejected"],
        process=len(live["process"]["mutations"]),
        probe=len(live["probe"]["mutations"]),
    )


def counterexamples(package, exposure, audit):
    from contract_053 import digest, one_trial
    from reinforcement_054 import chain, surface_evidence
    from check_mcu_export_053 import check_answer

    idx = read(package / "receipt.json")
    src = read(package / "source.json")
    routes = digest(src["routes"])
    board = src["key"]
    t = one_trial(idx, routes)
    extra = chain(t, routes, board)
    surface_evidence(src, extra)
    rejected = {}

    def fails(name, fn):
        try:
            fn()
        except ValueError as exc:
            rejected[name] = str(exc)
            return
        raise AssertionError("accepted " + name)

    fab, window = read(audit / "fabrication.json"), read(audit / "window.json")
    # The trusted copies have to match a separate cold execution in manufacturing().
    for label, part, key in (
        ("fabrication_log", None, "counterexamples"),
        ("process_log", "process", "mutations"),
        ("probe_log", "probe", "mutations"),
        ("fixture_examples", "probe", "supplemental_negative_fixtures"),
    ):
        changed = deepcopy(fab)
        win = deepcopy(window)
        obj = changed if part is None else win[part]
        obj[key] = {"unrelated": "passed"}
        fails(
            label,
            lambda: compare_controls(changed, win, fab["counterexamples"], window),
        )
    mutations = {
        "empty_split": lambda b: b["tree"]["log"][b["tree"]["selected"]][
            "split"
        ].update(cuts=[]),
        "other_balance": lambda b: b["balance"].update(board="0" * 64),
        "added_heat": lambda b: b["thermal"].insert(-1, deepcopy(b["thermal"][-1])),
        "negative_margin": lambda b: b["thermal"][-1].update(rail_margin_v=-1.0),
        "invalid_layer": lambda b: b["thermal"][-1]["hotspot"].__setitem__(1, -1),
        "foreign_xy": lambda b: b["thermal"][-1]["hotspot"].__setitem__(
            0, src["board"]["size"]
        ),
        "fictional_path": lambda b: b["pockets"].update(actions=[{"fictional": True}]),
    }
    for name, update in mutations.items():

        def modified():
            test = deepcopy(t)
            update(test["reinforcement"])
            surface_evidence(src, chain(test, routes, board))

        fails(name, modified)
    q = read(exposure / "0/request.json")
    a = read(exposure / "0/answer.json")
    check_answer(q, a, board)
    for name, change in {
        "negative_rise": dict(
            max_rise_k=-1,
            thermal_margin_k=q["conditions"]["max_rise_c"] + 1,
            hotspot=[*a["hotspot"][:2], q["conditions"]["ambient_c"] - 1],
        ),
        "negative_iterations": dict(iterations=-1),
        "heat_outside": dict(hotspot=[src["board"]["size"], 1, a["hotspot"][2]]),
        "production": dict(production=True),
        "mesh_self_assertion": dict(mesh_qualified=True),
    }.items():
        fails(name, lambda: check_answer(q, dict(a, **change), board))
    return dict(revision=idx["revision"], board=board, routes=routes, rejected=rejected)
