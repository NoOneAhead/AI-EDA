"""Budgeted autonomous regeneration followed by independent checks of one revision."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from common_024 import EXE, run, read, save, sha, enc
from contract_051 import need
from contract_053 import latest_generation
import branch_048 as branch
import cold_052 as cold

import heat_review_052 as heat

HERE = Path(__file__).resolve().parent
LIB = HERE.parent / "library"


def review_board(p, folder):
    import mcu_erc_053 as erc
    import mcu_fab_053 as fab
    import mcu_window_053 as window
    import mcu_card_053 as card

    folder.mkdir(parents=True)
    save(folder / "cards.json", card.verify(LIB, None))
    save(folder / "electrical.json", erc.audit(p))
    report = fab.inspect(p)
    report["counterexamples"] = fab.mutations(p, folder)
    save(folder / "fabrication.json", report)
    save(folder / "window.json", window.audit(p, mutate=True))
    import mcu_origin_053 as origin

    save(
        folder / "origin.json",
        origin.audit(p, True, folder / "fabrication.json", folder / "window.json"),
    )
    signal_review(p, folder)


def signal_review(p, folder):
    for name in (
        "clock_feedback",
        "clock_copper",
        "mcu_io",
        "clock_witness",
        "clock_startup",
        "mcu_factory",
        "mcu_header_fit",
    ):
        subprocess.run(
            [
                sys.executable,
                "-B",
                HERE / f"{name}_053.py",
                "--package",
                p,
                "--out",
                folder / f"{name}.json",
                "--mutate",
            ],
            check=True,
        )


def rail(p, dest, pitch, exe):
    """Keep the actual request and raw transfer matrices for an independent rerun."""
    import mcu_supply_f0 as dc

    dest.mkdir(parents=True)
    source = p / "source.json"
    d = read(source)
    q = dict(
        op="rail_envelope",
        board=d["board"],
        routes=d["routes"],
        domains=d["supply_audit"]["domains"],
        copper_c=75.0,
        max_drop_fraction=0.015,
        pitch_um=pitch,
        plane_refinement=4,
        contact_refine_max=5,
        detail=True,
        matrices=True,
    )
    payload = enc(q)
    (dest / "request.json").write_bytes(payload)
    v = subprocess.run(
        [exe, "hdi", "-"],
        input=payload,
        stdout=subprocess.PIPE,
        check=True,
        timeout=240,
    ).stdout
    (dest / "answer.json").write_bytes(v)
    result = dc.audit(d, json.loads(v))
    result.update(
        faults=dc.faults(d),
        matrix_sha256=sha256(v).hexdigest(),
        request_sha256=sha256(payload).hexdigest(),
        engine=sha(exe),
        routes_sha256=sha256(enc(q["routes"])).hexdigest(),
        source_sha256=sha(source),
    )
    save(dest / "report.json", result)
    print(pitch, result["conflicts"], flush=True)


def edit_check(q, root, exe):
    with subprocess.Popen(
        [exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as proc:
        try:
            branch.verify(branch.Client(proc), q, exe, root / "branch")
        finally:
            proc.stdin.close()


def si_interval(folder, out, ceiling=None):
    subprocess.run(
        [
            sys.executable,
            "-B",
            HERE / "clock_si_053/continuous.py",
            "--input",
            folder / "input.json",
            "--result",
            folder / "result.json",
            "--out",
            out,
            "--mutate",
            *([] if ceiling is None else ["--gm-max-ms", str(ceiling)]),
        ],
        check=True,
    )


def signal_checks(pkg, root):
    subprocess.run(
        [
            sys.executable,
            "-B",
            HERE / "clock_si_053/replay.py",
            "--package",
            pkg,
            "--library",
            LIB,
            "--out",
            root / "si",
            "--levels",
            "4,8,16,32,64",
            "--workers",
            "1",
            "--mutate",
        ],
        check=True,
    )
    si_interval(root / "si", root / "si/interval.json")
    si_interval(root / "si", root / "si/stress.json", 20)


def supply_checks(pkg, root, exe):
    for pitch in (500, 400):
        rail(pkg, root / str(pitch), pitch, exe)
    import mcu_load_053 as load
    import mcu_partition_053 as partition

    source = pkg / "source.json"
    matrix = [root / str(pitch) for pitch in (500, 400)]
    save(root / "loads.json", load.assess(source, matrix))
    save(root / "partition.json", partition.assess(source, root / "loads.json", matrix))


def independent_checks(root, exe, *, parallel=False):
    """Only after the timed cold pair. Each task reads the same package and
    owns a separate output directory. Join before measuring any transactions."""
    import thermal_corner_053 as corner
    from functools import partial
    from audit_batch import ordered

    pkg = root / "cold/initial/package"
    before = sha(pkg / "receipt.json")
    tasks = [
        partial(review_board, pkg, root / "audit"),
        partial(signal_checks, pkg, root),
        partial(supply_checks, pkg, root, exe),
        partial(heat.audit, pkg, exe, root / "heat", bind=corner.bind),
        partial(corner.execute, pkg, root / "exposure", exe),
    ]
    # Give the long exposure and heat sweeps the first two worker slots.
    ordered(tasks, parallel=parallel, reverse_submit=True)
    need(before == sha(pkg / "receipt.json"), "package changed while reviewing")


def resolve(root, exe, *, generation=53, parallel=False):
    independent_checks(root, exe, parallel=parallel)
    q = read(root / "cold/initial/input.json")
    if generation >= 60:
        from transport_060 import exercise

        exercise(q, root / "branch", exe)
    else:
        edit_check(q, root, exe)


def integrity(root, exe, *, generation=53):
    import contract_053 as contract
    from copy import deepcopy

    paths = {
        k: f"audit/{k}.json"
        for k in (
            "origin",
            "electrical",
            "cards",
            "fabrication",
            "window",
            "clock_feedback",
            "clock_copper",
            "clock_witness",
            "mcu_io",
            "clock_startup",
            "mcu_factory",
            "mcu_header_fit",
        )
    }
    paths.update({str(h): f"{h}/report.json" for h in (400, 500)})
    paths.update(
        edit="branch/summary.json",
        heat="heat/summary.json",
        exposure="exposure/summary.json",
        export="exposure/export.json",
        loads="loads.json",
        partition="partition.json",
        si="si/audit.json",
        interval="si/interval.json",
        si_stress="si/stress.json",
        si_input="si/input.json",
        si_result="si/result.json",
        cold="cold/cold.json",
        receipt="cold/initial/package/receipt.json",
    )
    if generation >= 56:
        paths["diagnostics"] = "physical/summary.json"
    save(root / "inputs.json", paths)
    v = contract.audit(root, paths, generation=generation)
    need(v["engine"] == sha(exe), "execution identity")
    receipt = read(root / paths["receipt"])
    q = read(root / "cold/initial/input.json")
    failures = {}
    for label, job in {
        "manual": dict(q, brief=dict(q["brief"], recover=True)),
        "shape": dict(q, brief=dict(q["brief"], placement=[])),
        "coordinates": dict(q, board={}),
        "unbudgeted": dict(
            q, common=dict(q["common"], budget=dict(q["common"]["budget"], time_s=0))
        ),
        "wrong_rule": dict(q, common=dict(q["common"], min_finished_via_mm=2.0)),
        "signoff": dict(q, common=dict(q["common"], certified=True)),
    }.items():
        ans = run(job, root / label, strict=False, exe=exe)
        need(
            ans.get("error") and not (root / label).exists(),
            "invalid request accepted " + label,
        )
        failures[label] = ans["error"]
    for label in (
        "foreign_copper",
        "duplicate_match",
        "different_board",
        "false_success",
    ):
        alt = deepcopy(receipt)
        record = next(
            x
            for x in alt["earlier_attempts"]
            if x["stage"] == "copper" and x["ok"] and x["revision"] == v["board"]
        )
        match = contract.one_trial(alt, v["routes_sha256"])
        if label == "foreign_copper":
            match["route_sha256"] = "0" * 64
        elif label == "duplicate_match":
            record["trials"].append(match)
        elif label == "different_board":
            alt["board"] = "0" * 64
        else:
            record["ok"] = False
        try:
            contract.one_trial(alt, v["routes_sha256"])
        except ValueError as e:
            failures[label] = str(e)
        need(label in failures, "unbound evidence accepted " + label)
    v.update(rejections=failures)
    save(root / "contract.json", v)
    print(
        {
            k: v[k]
            for k in ("status", "revision", "counts", "closed", "new", "regressions")
        },
        flush=True,
    )
    return v


def project(project, exe, root, *, generation=53, parallel=False):
    need(__debug__ and not root.exists(), "fresh output with assertions required")
    root.mkdir(parents=True)
    c = cold.run(project, exe, root / "cold")
    need(c["within_budget"] and c["repeated"], "budget or cold determinism")
    resolve(root, exe, generation=generation, parallel=parallel)
    if generation >= 55:
        from thermal_projection_055 import survey

        diagnosis = survey(
            root / "cold/initial/package",
            root / "projections",
            sha(exe),
            execute_with=exe,
        )
        save(root / "projections/survey.json", diagnosis)
    if generation >= 56:
        from controller_056 import generate

        save(
            root / "physical/summary.json",
            generate(root / "cold/initial/package", root, sha(exe), exe, generation=generation, parallel=parallel),
        )
    return integrity(root, exe, generation=generation)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--exe", type=Path, default=EXE)
    p.add_argument("--project", type=int, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--generation", type=int, choices=range(53, latest_generation() + 1), default=53)
    args = p.parse_args()
    project(args.project, args.exe.resolve(), args.out, generation=args.generation)
